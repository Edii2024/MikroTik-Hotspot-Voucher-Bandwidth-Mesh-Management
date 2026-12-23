import { useEffect, useMemo, useState } from 'react'
import { api, loadAuth, qs } from '../api.js'
import { atLeast, bytes, dateTime, duration, money, relative } from '../format.js'
import { Empty, ErrorBox, Icon, Loading, Sheet, StatusPill, copyText, shareText, useLoad, useToast } from '../ui.jsx'

const STATUSES = ['', 'unused', 'active', 'expired', 'disabled']
const PER_PAGE = 30

export default function Vouchers({ auth, brand }) {
  const [status, setStatus] = useState('')
  const [search, setSearch] = useState('')
  const [term, setTerm] = useState('')
  const [items, setItems] = useState([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState(null)
  const [generating, setGenerating] = useState(false)
  const lookups = useLoad(() => Promise.all([api('/plans'), api('/sites')]).then(([plans, sites]) => ({ plans, sites })))
  const planById = useMemo(() => Object.fromEntries((lookups.data?.plans || []).map(p => [p.id, p])), [lookups.data])

  useEffect(() => { const t = setTimeout(() => setTerm(search.trim()), 350); return () => clearTimeout(t) }, [search])

  async function load(p = 1) {
    setBusy(true); setError('')
    try {
      const r = await api(`/vouchers${qs({ status, search: term, page: p, per_page: PER_PAGE })}`)
      setItems(prev => (p === 1 ? r.items : [...prev, ...r.items]))
      setTotal(r.total); setPage(p)
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  useEffect(() => { load(1) }, [status, term]) // eslint-disable-line react-hooks/exhaustive-deps

  const replace = v => { setItems(list => list.map(x => (x.id === v.id ? v : x))); setSelected(v) }
  const remove = id => { setItems(list => list.filter(x => x.id !== id)); setTotal(t => t - 1); setSelected(null) }

  return (
    <div className="stack">
      <div className="searchbar">
        <Icon name="search" size={18} />
        <input type="search" placeholder="Search code, MAC or IP" value={search}
          onChange={e => setSearch(e.target.value)} autoCapitalize="none" autoCorrect="off" />
      </div>
      <div className="chips" role="tablist">
        {STATUSES.map(s => (
          <button key={s || 'all'} role="tab" aria-selected={status === s}
            className={`chip ${status === s ? 'active' : ''}`} onClick={() => setStatus(s)}>{s || 'All'}</button>
        ))}
      </div>

      {error && <ErrorBox error={error} onRetry={() => load(1)} />}
      {busy && items.length === 0 ? <Loading /> : items.length === 0 && !error ? (
        <Empty icon="ticket" text={term || status ? 'No vouchers match.' : 'No vouchers yet. Tap + to create some.'} />
      ) : (
        <>
          <p className="muted small">{total.toLocaleString()} voucher{total === 1 ? '' : 's'}</p>
          <ul className="list">
            {items.map(v => (
              <li key={v.id}>
                <button className="list-item" onClick={() => setSelected(v)}>
                  <span className="plan-dot" style={{ background: planById[v.plan_id]?.color || 'var(--muted)' }} />
                  <span className="li-main">
                    <span className="code">{v.code}</span>
                    <span className="muted small">
                      {planById[v.plan_id]?.name || `Plan #${v.plan_id}`}
                      {v.expires_at && v.status === 'active' ? ` · ends ${relative(v.expires_at)}` : ''}
                    </span>
                  </span>
                  <StatusPill status={v.status} />
                </button>
              </li>
            ))}
          </ul>
          {items.length < total && (
            <button className="btn btn-ghost btn-block" disabled={busy} onClick={() => load(page + 1)}>
              {busy ? 'Loading…' : 'Load more'}
            </button>
          )}
        </>
      )}

      {atLeast(auth.role, 'reseller') && (
        <button className="fab" onClick={() => setGenerating(true)} aria-label="Create vouchers"><Icon name="plus" size={26} /></button>
      )}
      {selected && (
        <VoucherSheet v={selected} plan={planById[selected.plan_id]} auth={auth} brand={brand}
          onClose={() => setSelected(null)} onChange={replace} onDelete={remove} />
      )}
      {generating && (
        <GenerateSheet lookups={lookups} brand={brand} onClose={() => setGenerating(false)}
          onDone={() => { setStatus(''); load(1) }} />
      )}
    </div>
  )
}

function ticketText(brand, v, plan) {
  const lines = [`${brand.company_name} WiFi voucher`, `Code: ${v.code}`]
  if (v.password && v.password !== v.code) lines.push(`Password: ${v.password}`)
  if (plan) lines.push(`Plan: ${plan.name}`)
  return lines.join('\n')
}

function VoucherSheet({ v, plan, auth, brand, onClose, onChange, onDelete }) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const canEdit = atLeast(auth.role, 'operator')

  async function act(fn, okText) {
    setBusy(true)
    try { const r = await fn(); if (okText) toast(okText); return r } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const patch = (body, okText) => act(() => api(`/vouchers/${v.id}`, { method: 'PATCH', body }).then(onChange), okText)
  const bulk = async (action, okText) => {
    await act(() => api('/vouchers/bulk', { method: 'POST', body: { ids: [v.id], action } }), okText)
    const fresh = await api(`/vouchers/${v.id}`).catch(() => null)
    if (fresh) onChange(fresh)
  }
  async function del() {
    if (!confirm(`Delete voucher ${v.code}? It is also removed from the router.`)) return
    const ok = await act(() => api(`/vouchers/${v.id}`, { method: 'DELETE' }), 'Voucher deleted')
    if (ok) onDelete(v.id)
  }
  async function share() {
    const r = await shareText('WiFi voucher', ticketText(brand, v, plan))
    if (r === 'copied') toast('Copied to clipboard')
  }

  return (
    <Sheet title="Voucher" onClose={onClose}>
      <div className="ticket">
        <span className="code code-lg">{v.code}</span>
        {v.password && v.password !== v.code && <span className="muted">Password: <b className="code">{v.password}</b></span>}
        <div className="row gap">
          <StatusPill status={v.status} />
          {!v.synced && <span className="pill pill-warn" title={v.sync_error}>not on router</span>}
        </div>
        <div className="row gap">
          <button className="btn btn-ghost" onClick={async () => toast((await copyText(v.code)) ? 'Code copied' : 'Copy failed', 'ok')}>
            <Icon name="copy" size={18} /> Copy</button>
          <button className="btn btn-ghost" onClick={share}><Icon name="share" size={18} /> Share</button>
        </div>
      </div>

      <dl className="details">
        <dt>Plan</dt><dd>{plan ? `${plan.name} · ${money(v.price, brand.currency)}` : `#${v.plan_id}`}</dd>
        <dt>Created</dt><dd>{dateTime(v.created_at)}</dd>
        <dt>Activated</dt><dd>{dateTime(v.activated_at)}</dd>
        <dt>Expires</dt><dd>{v.expires_at ? `${dateTime(v.expires_at)} (${relative(v.expires_at)})` : '—'}</dd>
        <dt>Device</dt><dd className="code">{v.mac_address || '—'}</dd>
        <dt>Last IP</dt><dd>{v.last_ip || '—'}</dd>
        <dt>Usage</dt><dd>↓ {bytes(v.bytes_out)} · ↑ {bytes(v.bytes_in)} · {duration(v.uptime_seconds)}</dd>
        {v.sync_error && <><dt>Sync error</dt><dd className="text-err">{v.sync_error}</dd></>}
      </dl>

      {canEdit && (
        <div className="actions">
          <span className="label">Extend</span>
          <div className="row gap">
            {[1, 24, 168].map(h => (
              <button key={h} className="btn btn-ghost" disabled={busy}
                onClick={() => patch({ extend_hours: h }, `Extended by ${h < 24 ? `${h}h` : `${h / 24}d`}`)}>
                +{h < 24 ? `${h}h` : `${h / 24}d`}</button>
            ))}
          </div>
          <div className="row gap wrap">
            {v.status === 'disabled'
              ? <button className="btn btn-ghost" disabled={busy} onClick={() => bulk('enable', 'Voucher enabled')}>Enable</button>
              : <button className="btn btn-ghost" disabled={busy} onClick={() => bulk('disable', 'Voucher disabled')}>Disable</button>}
            {v.mac_address && <button className="btn btn-ghost" disabled={busy} onClick={() => bulk('reset_mac', 'Device lock cleared')}>Reset device</button>}
            {!v.synced && <button className="btn btn-ghost" disabled={busy} onClick={() => bulk('resync', 'Re-sent to router')}>Retry sync</button>}
            {atLeast(auth.role, 'admin') && <button className="btn btn-danger" disabled={busy} onClick={del}>Delete</button>}
          </div>
        </div>
      )}
    </Sheet>
  )
}

function GenerateSheet({ lookups, brand, onClose, onDone }) {
  const toast = useToast()
  const plans = (lookups.data?.plans || []).filter(p => p.is_active)
  const sites = lookups.data?.sites || []
  const [form, setForm] = useState({ site_id: '', plan_id: '', quantity: 1, note: '' })
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const set = (k, val) => setForm(f => ({ ...f, [k]: val }))

  useEffect(() => {
    setForm(f => ({ ...f, site_id: f.site_id || sites[0]?.id || '', plan_id: f.plan_id || plans[0]?.id || '' }))
  }, [lookups.data]) // eslint-disable-line react-hooks/exhaustive-deps

  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    try {
      const r = await api('/vouchers/generate', { method: 'POST', body: {
        site_id: Number(form.site_id), plan_id: Number(form.plan_id), quantity: Number(form.quantity), note: form.note } })
      setResult(r); onDone()
      const failed = r.sync && (r.sync.failed || r.sync.errors?.length)
      toast(`${r.vouchers.length} voucher${r.vouchers.length > 1 ? 's' : ''} created${failed ? ' (some not synced)' : ''}`, failed ? 'warn' : 'ok')
    } catch (err) { toast(err.message, 'err') } finally { setBusy(false) }
  }

  if (lookups.loading) return <Sheet title="Create vouchers" onClose={onClose}><Loading /></Sheet>
  if (lookups.error) return <Sheet title="Create vouchers" onClose={onClose}><ErrorBox error={lookups.error} onRetry={lookups.reload} /></Sheet>

  if (result) {
    const plan = plans.find(p => p.id === result.batch.plan_id)
    const all = result.vouchers.map(v => ticketText(brand, v, plan)).join('\n\n')
    const printUrl = `/api/v1/vouchers/print${qs({ batch_id: result.batch.id, token: loadAuth()?.access_token })}`
    return (
      <Sheet title={`Batch #${result.batch.id}`} onClose={onClose} footer={
        <div className="row gap">
          <button className="btn btn-ghost grow" onClick={async () => {
            const r = await shareText('WiFi vouchers', all); if (r === 'copied') toast('Copied to clipboard') }}>
            <Icon name="share" size={18} /> Share</button>
          <a className="btn btn-primary grow" href={printUrl} target="_blank" rel="noopener"><Icon name="print" size={18} /> Print</a>
        </div>}>
        <p className="muted small">{plan?.name} · {money(result.batch.total_value, brand.currency)} total</p>
        <ul className="code-list">
          {result.vouchers.map(v => (
            <li key={v.id}>
              <span className="code">{v.code}</span>
              {v.password !== v.code && <span className="muted code">{v.password}</span>}
              <button className="icon-btn" aria-label={`Copy ${v.code}`}
                onClick={async () => toast((await copyText(v.code)) ? 'Copied' : 'Copy failed')}><Icon name="copy" size={18} /></button>
            </li>
          ))}
        </ul>
        <button className="btn btn-ghost btn-block" onClick={() => setResult(null)}>Create more</button>
      </Sheet>
    )
  }

  if (!plans.length || !sites.length) {
    return <Sheet title="Create vouchers" onClose={onClose}>
      <Empty icon="ticket" text={!sites.length ? 'Add a site in the admin panel first.' : 'Create an active plan in the admin panel first.'} />
    </Sheet>
  }

  const plan = plans.find(p => p.id === Number(form.plan_id))
  return (
    <Sheet title="Create vouchers" onClose={onClose} footer={
      <button className="btn btn-primary btn-block" form="gen-form" disabled={busy}>
        {busy ? 'Creating…' : `Create ${form.quantity || ''} voucher${Number(form.quantity) === 1 ? '' : 's'}`}</button>}>
      <form id="gen-form" className="stack" onSubmit={submit}>
        {sites.length > 1 && (
          <label className="field"><span>Site</span>
            <select value={form.site_id} onChange={e => set('site_id', e.target.value)}>
              {sites.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </label>
        )}
        <div className="field"><span>Plan</span>
          <div className="plan-grid">
            {plans.map(p => (
              <button type="button" key={p.id} className={`plan-opt ${Number(form.plan_id) === p.id ? 'active' : ''}`}
                style={{ '--plan': p.color }} onClick={() => set('plan_id', p.id)}>
                <strong>{p.name}</strong>
                <span className="muted small">{money(p.price, brand.currency)}</span>
              </button>
            ))}
          </div>
        </div>
        <label className="field"><span>Quantity</span>
          <div className="stepper">
            <button type="button" className="btn btn-ghost" onClick={() => set('quantity', Math.max(1, Number(form.quantity) - 1))} aria-label="Fewer">−</button>
            <input type="number" inputMode="numeric" min="1" max="5000" value={form.quantity}
              onChange={e => set('quantity', e.target.value)} required />
            <button type="button" className="btn btn-ghost" onClick={() => set('quantity', Math.min(5000, Number(form.quantity) + 1))} aria-label="More">+</button>
          </div>
        </label>
        <label className="field"><span>Note (optional)</span>
          <input value={form.note} onChange={e => set('note', e.target.value)} placeholder="e.g. Shop counter" />
        </label>
        {plan && <p className="muted small">Total value {money(plan.price * Number(form.quantity || 0), brand.currency)}</p>}
      </form>
    </Sheet>
  )
}
