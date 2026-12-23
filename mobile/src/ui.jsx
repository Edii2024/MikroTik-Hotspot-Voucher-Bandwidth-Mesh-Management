import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'

/* ---------- toast ---------- */
const ToastCtx = createContext(() => {})
export const useToast = () => useContext(ToastCtx)

export function ToastProvider({ children }) {
  const [toast, setToast] = useState(null)
  const timer = useRef()
  const show = useCallback((text, kind = 'ok') => {
    clearTimeout(timer.current)
    setToast({ text, kind })
    timer.current = setTimeout(() => setToast(null), 3200)
  }, [])
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {toast && <div className={`toast toast-${toast.kind}`} role="status">{toast.text}</div>}
    </ToastCtx.Provider>
  )
}

/* ---------- bottom sheet ---------- */
export function Sheet({ title, onClose, children, footer }) {
  useEffect(() => {
    const onKey = e => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    document.body.classList.add('no-scroll')
    return () => { document.removeEventListener('keydown', onKey); document.body.classList.remove('no-scroll') }
  }, [onClose])
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet" role="dialog" aria-modal="true" aria-label={title} onClick={e => e.stopPropagation()}>
        <div className="sheet-handle" />
        <div className="sheet-head">
          <h2>{title}</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
        </div>
        <div className="sheet-body">{children}</div>
        {footer && <div className="sheet-foot">{footer}</div>}
      </div>
    </div>
  )
}

/* ---------- data loader ---------- */
export function useLoad(fn, deps = [], { interval } = {}) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const fnRef = useRef(fn)
  fnRef.current = fn
  const reload = useCallback(async (quiet = false) => {
    if (!quiet) setState(s => ({ ...s, loading: true }))
    try {
      const data = await fnRef.current()
      setState({ data, error: null, loading: false })
    } catch (e) {
      setState(s => ({ ...s, error: e.message, loading: false }))
    }
  }, [])
  useEffect(() => { reload() }, deps) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!interval) return
    const id = setInterval(() => { if (document.visibilityState === 'visible') reload(true) }, interval)
    return () => clearInterval(id)
  }, [interval, reload])
  return { ...state, reload }
}

export function Loading() {
  return <div className="center muted"><span className="spinner" /> Loading…</div>
}

export function ErrorBox({ error, onRetry }) {
  return (
    <div className="card error-box">
      <p>{error}</p>
      {onRetry && <button className="btn btn-ghost" onClick={() => onRetry()}>Try again</button>}
    </div>
  )
}

export function Empty({ icon = 'inbox', text }) {
  return <div className="empty"><Icon name={icon} size={32} /><p>{text}</p></div>
}

export function StatusPill({ status }) {
  return <span className={`pill pill-${status}`}>{status.replace('_', ' ')}</span>
}

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true } catch { return false }
}

export async function shareText(title, text) {
  if (navigator.share) {
    try { await navigator.share({ title, text }); return 'shared' } catch (e) { if (e.name === 'AbortError') return 'cancelled' }
  }
  return (await copyText(text)) ? 'copied' : 'failed'
}

/* ---------- icons (inline, stroke-based) ---------- */
const PATHS = {
  chart: 'M4 20V11M10 20V5M16 20v-6M21 20H3',
  back: 'M15 5l-7 7 7 7',
  home: 'M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10',
  ticket: 'M3 8a2 2 0 0 0 2-2h14a2 2 0 0 0 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 0-2 2H5a2 2 0 0 0-2-2v-2a2 2 0 0 0 0-4zM10 6v12',
  wifi: 'M2 9a15 15 0 0 1 20 0M5.5 12.5a10 10 0 0 1 13 0M9 16a5 5 0 0 1 6 0M12 19.5h.01',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z',
  menu: 'M4 6h16M4 12h16M4 18h16',
  plus: 'M12 5v14M5 12h14',
  x: 'M6 6l12 12M18 6L6 18',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4',
  refresh: 'M20 11a8 8 0 0 0-14.9-4M4 4v4h4M4 13a8 8 0 0 0 14.9 4M20 20v-4h-4',
  copy: 'M9 9h10v10H9zM5 15V5h10',
  share: 'M12 3v12M7 8l5-5 5 5M5 13v6h14v-6',
  print: 'M7 9V3h10v6M7 17H4v-7h16v7h-3M7 14h10v7H7z',
  router: 'M3 14h18v6H3zM7 17h.01M11 17h.01M8 14l-2-6M16 14l2-6',
  logout: 'M15 4h4v16h-4M10 16l4-4-4-4M14 12H3',
  key: 'M14 10a4 4 0 1 0-3 3.9V17h2v2h2v2h3v-3l-4-4.1A4 4 0 0 0 14 10z',
  external: 'M14 4h6v6M20 4l-9 9M18 14v6H4V6h6',
  check: 'M5 12l5 5 9-10',
  inbox: 'M3 13l3-8h12l3 8v6H3zM3 13h5l1 3h6l1-3h5',
  kick: 'M18 6L6 18M8 6h10v10',
}
export function Icon({ name, size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={PATHS[name]} /></svg>
  )
}
