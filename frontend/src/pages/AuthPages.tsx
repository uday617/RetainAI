import { useState, type FormEvent, type ReactNode } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { useAuth } from '../context/AuthContext'
import { api } from '../services/api'

const emailSchema = z.email()
const passwordSchema = z.string().min(12, 'Use at least 12 characters').max(128)

function AuthFrame({ title, children }: { title: string; children: ReactNode }) {
  const { user, loading } = useAuth()
  if (!loading && user) return <Navigate to="/" replace />
  return <main className="auth-page"><Link className="brand auth-brand" to="/"><span className="brand-mark">R</span><span>retain<span className="brand-ai">ai</span></span></Link><section className="auth-card"><p className="eyebrow">RETAINAI WORKSPACE</p><h1>{title}</h1>{children}</section></main>
}

export function LoginPage() {
  const { signIn } = useAuth()
  const navigate = useNavigate()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError('')
    const form = new FormData(event.currentTarget)
    const email = String(form.get('email') || '').trim()
    const password = String(form.get('password') || '')
    const parsedEmail = emailSchema.safeParse(email)
    if (!parsedEmail.success || !password) { setError('Enter a valid email and password.'); return }
    setBusy(true)
    try { await signIn(email, password); navigate('/', { replace: true }) }
    catch { setError('Email or password is incorrect.') }
    finally { setBusy(false) }
  }
  return <AuthFrame title="Welcome back"><form className="auth-form" onSubmit={submit}><label>Email<input name="email" type="email" autoComplete="email" required /></label><label>Password<input name="password" type="password" autoComplete="current-password" required /></label><p className="auth-switch"><Link to="/forgot-password">Forgot your password?</Link></p>{error && <p className="form-error" role="alert">{error}</p>}<button className="button-primary auth-submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button></form><p className="auth-switch">New to RetainAI? <Link to="/register">Create an account</Link></p></AuthFrame>
}

export function ForgotPasswordPage() {
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setMessage(''); setError('')
    const email = String(new FormData(event.currentTarget).get('email') || '').trim()
    if (!emailSchema.safeParse(email).success) { setError('Enter a valid email address.'); return }
    setBusy(true)
    try { const result = await api.post<{ message: string }>('/auth/forgot-password', { email }); setMessage(result.data.message) }
    catch { setError('Password reset email is not available. Ask your administrator to configure SMTP.') }
    finally { setBusy(false) }
  }
  return <AuthFrame title="Reset your password"><form className="auth-form" onSubmit={submit}><label>Account email<input type="email" name="email" autoComplete="email" required /></label>{message && <p className="inline-message" role="status">{message}</p>}{error && <p className="form-error" role="alert">{error}</p>}<button className="button-primary auth-submit" disabled={busy}>{busy ? 'Sending…' : 'Send reset link'}</button></form><p className="auth-switch"><Link to="/login">Back to sign in</Link></p></AuthFrame>
}

export function ResetPasswordPage() {
  const [params] = useSearchParams()
  const token = params.get('token') || ''
  const navigate = useNavigate()
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(''); setMessage('')
    const password = String(new FormData(event.currentTarget).get('password') || '')
    if (!passwordSchema.safeParse(password).success) { setError('Use a password with at least 12 characters.'); return }
    setBusy(true)
    try { await api.post('/auth/reset-password', { token, password }); setMessage('Password reset. You can sign in now.'); setTimeout(() => navigate('/login', { replace: true }), 800) }
    catch { setError('This reset link is invalid, expired, or already used. Request a new one.') }
    finally { setBusy(false) }
  }
  return <AuthFrame title="Choose a new password"><form className="auth-form" onSubmit={submit}><label>New password<input type="password" name="password" minLength={12} maxLength={128} autoComplete="new-password" required /></label><span className="field-help">At least 12 characters. Reset links expire after 30 minutes and work once.</span>{message && <p className="inline-message" role="status">{message}</p>}{error && <p className="form-error" role="alert">{error}</p>}<button className="button-primary auth-submit" disabled={busy || !token}>{busy ? 'Saving…' : 'Reset password'}</button></form><p className="auth-switch"><Link to="/login">Back to sign in</Link></p></AuthFrame>
}

export function RegisterPage() {
  const { signUp } = useAuth()
  const navigate = useNavigate()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError('')
    const form = new FormData(event.currentTarget)
    const name = String(form.get('name') || '').trim()
    const email = String(form.get('email') || '').trim()
    const password = String(form.get('password') || '')
    const organization = String(form.get('organization') || '').trim()
    if (!name || !emailSchema.safeParse(email).success || !passwordSchema.safeParse(password).success || organization.length < 2) {
      setError('Enter your name, a valid email, an organization, and a password with at least 12 characters.'); return
    }
    setBusy(true)
    try { await signUp(name, email, password, organization); navigate('/', { replace: true }) }
    catch { setError('We could not create this account. The email may already be registered.') }
    finally { setBusy(false) }
  }
  return <AuthFrame title="Create your workspace"><form className="auth-form" onSubmit={submit}><label>Your name<input name="name" autoComplete="name" maxLength={120} required /></label><label>Work email<input name="email" type="email" autoComplete="email" required /></label><label>Organization<input name="organization" maxLength={160} required /></label><label>Password<input name="password" type="password" autoComplete="new-password" minLength={12} maxLength={128} required /><span className="field-help">At least 12 characters</span></label>{error && <p className="form-error" role="alert">{error}</p>}<button className="button-primary auth-submit" disabled={busy}>{busy ? 'Creating…' : 'Create account'}</button></form><p className="auth-switch">Already have an account? <Link to="/login">Sign in</Link></p></AuthFrame>
}
