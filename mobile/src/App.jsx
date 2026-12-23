import { useCallback, useEffect, useState } from 'react'
import { api, loadAuth, saveAuth, setUnauthorizedHandler } from './api.js'
import { atLeast } from './format.js'
import { Icon } from './ui.jsx'
import Login from './screens/Login.jsx'
import Dashboard from './screens/Dashboard.jsx'
import Vouchers from './screens/Vouchers.jsx'
import Sessions from './screens/Sessions.jsx'
import Security from './screens/Security.jsx'
import More from './screens/More.jsx'
import Reports from './screens/Reports.jsx'

const TABS = [
  // not in the tab bar: opened from Home and More
  { id: 'reports', label: 'Reports', icon: 'chart', Screen: Reports, hidden: true, back: 'more' },
  { id: 'home', label: 'Home', icon: 'home', Screen: Dashboard },
  { id: 'vouchers', label: 'Vouchers', icon: 'ticket', Screen: Vouchers },
  { id: 'sessions', label: 'Live', icon: 'wifi', Screen: Sessions, min: 'operator' },
  { id: 'security', label: 'Security', icon: 'shield', Screen: Security, min: 'operator' },
  { id: 'more', label: 'More', icon: 'menu', Screen: More },
]

export default function App() {
  const [auth, setAuth] = useState(loadAuth)
  const [brand, setBrand] = useState({ company_name: 'SuuLink Voucher Wifi', currency: '' })
  const [tab, setTab] = useState(() => (location.hash.slice(1) || 'home'))

  const logout = useCallback(() => { saveAuth(null); setAuth(null) }, [])
  useEffect(() => { setUnauthorizedHandler(logout) }, [logout])
  useEffect(() => { api('/public-settings', { auth: false }).then(setBrand).catch(() => {}) }, [])
  useEffect(() => { history.replaceState(null, '', `#${tab}`) }, [tab])

  if (!auth) return <Login brand={brand} onLogin={a => { saveAuth(a); setAuth(a) }} />

  const tabs = TABS.filter(t => !t.min || atLeast(auth.role, t.min))
  const current = tabs.find(t => t.id === tab) || tabs.find(t => !t.hidden)
  const { Screen } = current

  return (
    <div className="app">
      <header className="topbar">
        {current.back ? (
          <button className="icon-btn" onClick={() => setTab(current.back)} aria-label="Back"><Icon name="back" /></button>
        ) : brand.company_logo_url
          ? <img src={brand.company_logo_url} alt="" className="topbar-logo" />
          : <span className="topbar-mark"><Icon name="wifi" size={18} /></span>}
        <div className="topbar-title">
          <strong>{current.label === 'Home' ? brand.company_name : current.label}</strong>
          <small>{auth.username} · <span className="cap">{auth.role.replace('_', ' ')}</span></small>
        </div>
      </header>
      <main className="content">
        <Screen key={current.id} auth={auth} brand={brand} logout={logout} goto={setTab} />
      </main>
      <nav className="tabbar" aria-label="Main">
        {tabs.filter(t => !t.hidden).map(t => (
          <button key={t.id} className={t.id === current.id || t.id === current.back ? 'active' : ''} onClick={() => setTab(t.id)}
            aria-current={t.id === current.id ? 'page' : undefined}>
            <Icon name={t.icon} />
            <span>{t.label}</span>
          </button>
        ))}
      </nav>
    </div>
  )
}
