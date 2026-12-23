// Same-origin API client. The token lives in localStorage so the installed app stays signed in.
// The desktop admin panel (same origin) keeps its session in mv_token / mv_role / mv_user; both apps
// read and write each other's keys, so switching between mobile and desktop view keeps you signed in.
const KEY = 'mv_mobile_auth'
const PANEL = { token: 'mv_token', role: 'mv_role', user: 'mv_user' }

export function loadAuth() {
  try {
    const own = JSON.parse(localStorage.getItem(KEY))
    const panelToken = localStorage.getItem(PANEL.token)
    // The panel signed in (or out and in as someone else) since: its session wins.
    if (panelToken && (!own || own.access_token !== panelToken)) {
      return { access_token: panelToken, role: localStorage.getItem(PANEL.role) || 'operator',
               username: localStorage.getItem(PANEL.user) || '' }
    }
    return own || null
  } catch { return null }
}
export function saveAuth(auth) {
  try {
    if (auth) {
      localStorage.setItem(KEY, JSON.stringify(auth))
      localStorage.setItem(PANEL.token, auth.access_token)
      localStorage.setItem(PANEL.role, auth.role)
      localStorage.setItem(PANEL.user, auth.username || '')
    } else {
      [KEY, PANEL.token, PANEL.role, PANEL.user].forEach(k => localStorage.removeItem(k))
    }
  } catch { /* private mode */ }
}

let onUnauthorized = () => {}
export function setUnauthorizedHandler(fn) { onUnauthorized = fn }

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status }
}

function errorText(data, status) {
  const d = data && data.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d)) return d.map(e => `${(e.loc || []).slice(-1)[0] || ''}: ${e.msg}`).join('\n')
  if (status === 0) return 'Cannot reach the server. Check your connection.'
  return `Request failed (${status})`
}

export async function api(path, { method = 'GET', body, auth = true } = {}) {
  const headers = { Accept: 'application/json' }
  const a = loadAuth()
  if (auth && a) headers.Authorization = `Bearer ${a.access_token}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let res
  try {
    res = await fetch(`/api/v1${path}`, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined })
  } catch {
    throw new ApiError(0, errorText(null, 0))
  }
  let data = null
  try { data = await res.json() } catch { /* empty body */ }
  if (res.status === 401 && auth) {
    onUnauthorized()
    throw new ApiError(401, 'Your session expired. Please sign in again.')
  }
  if (!res.ok) throw new ApiError(res.status, errorText(data, res.status))
  return data
}

export const qs = params => {
  const p = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') p.set(k, v) })
  const s = p.toString()
  return s ? `?${s}` : ''
}
