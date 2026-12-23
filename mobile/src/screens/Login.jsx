import { useState } from 'react'
import { api } from '../api.js'
import { Icon } from '../ui.jsx'

export default function Login({ brand, onLogin }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(e) {
    e.preventDefault()
    setBusy(true); setError('')
    try {
      onLogin(await api('/auth/login', { method: 'POST', body: { username: username.trim(), password }, auth: false }))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <form className="login-card" onSubmit={submit}>
        <div className="login-brand">
          {brand.company_logo_url
            ? <img src={brand.company_logo_url} alt="" />
            : <span className="login-mark"><Icon name="wifi" size={30} /></span>}
          <h1>{brand.company_name}</h1>
          <p className="muted">Sign in to manage your hotspot</p>
        </div>
        <label className="field">
          <span>Username</span>
          <input value={username} onChange={e => setUsername(e.target.value)} autoComplete="username"
            autoCapitalize="none" autoCorrect="off" required />
        </label>
        <label className="field">
          <span>Password</span>
          <input type="password" value={password} onChange={e => setPassword(e.target.value)}
            autoComplete="current-password" required />
        </label>
        {error && <p className="form-error" role="alert">{error}</p>}
        <button className="btn btn-primary btn-block" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </div>
  )
}
