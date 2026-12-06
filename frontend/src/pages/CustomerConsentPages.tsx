import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { api } from '../services/api'

type ConsentState = {
  customer_id: string
  consent_status: 'unknown' | 'pending' | 'subscribed' | 'unsubscribed'
  consented_at: string | null
  consent_source: string | null
  policy_version: string | null
  unsubscribed_at: string | null
  delivery_status: 'unknown' | 'invalid' | 'soft_bounced' | 'hard_bounced'
  soft_bounce_count: number
}

type ConsentEvent = {
  id: string
  event_type: string
  source: string
  occurred_at: string
  policy_version: string | null
  evidence_reference: string | null
  actor_user_id: string | null
  recorded_at: string
}

function PublicConsentFrame({ title, children }: { title: string; children: ReactNode }) {
  return <main className="auth-page"><section className="auth-card">
    <p className="eyebrow">CUSTOMER EMAIL PREFERENCES</p>
    <h1>{title}</h1>
    {children}
    <p className="auth-switch"><Link to="/login">RetainAI workspace</Link></p>
  </section></main>
}

function actionTokenFromFragment(): string {
  return new URLSearchParams(window.location.hash.slice(1)).get('token') || ''
}

function clearActionTokenFromAddressBar() {
  window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`)
}

export function MarketingOptInPage() {
  const { organizationId = '' } = useParams()
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setMessage('')
    setError('')
    const formElement = event.currentTarget
    const form = new FormData(formElement)
    if (form.get('agreement') !== 'on') {
      setError('Please confirm that you want to receive marketing emails.')
      return
    }
    setBusy(true)
    try {
      await api.post(`/public/organizations/${organizationId}/marketing-opt-in`, {
        email: String(form.get('email') || '').trim(),
        agree_to_marketing: true,
      })
      setMessage('If the address is eligible, a confirmation email will be sent. No marketing email is sent until you confirm.')
      formElement.reset()
    } catch {
      setError('The confirmation request could not be processed. Please try again later.')
    } finally {
      setBusy(false)
    }
  }

  return <PublicConsentFrame title="Email subscription">
    <form className="auth-form" onSubmit={submit}>
      <label>Email address<input name="email" type="email" autoComplete="email" required /></label>
      <label className="consent-checkbox"><input name="agreement" type="checkbox" required />I want to receive marketing emails from this organization. I can unsubscribe at any time.</label>
      {message && <p className="inline-message" role="status">{message}</p>}
      {error && <p className="form-error" role="alert">{error}</p>}
      <button className="button-primary auth-submit" disabled={busy}>{busy ? 'Submitting…' : 'Request confirmation'}</button>
    </form>
  </PublicConsentFrame>
}

export function MarketingOptInConfirmationPage() {
  const token = actionTokenFromFragment()
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function confirm() {
    setBusy(true)
    setError('')
    try {
      const { data } = await api.post<{ message: string }>('/public/marketing-opt-in/confirm', { token })
      setMessage(data.message)
      clearActionTokenFromAddressBar()
    } catch {
      setError('This confirmation link is invalid, expired, or already used. Request a new confirmation.')
    } finally {
      setBusy(false)
    }
  }

  return <PublicConsentFrame title="Confirm your email subscription">
    <p className="muted">Confirm only if you asked to receive marketing emails from this organization.</p>
    {message && <p className="inline-message" role="status">{message}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    <button className="button-primary auth-submit" onClick={() => void confirm()} disabled={busy || !token || Boolean(message)}>
      {busy ? 'Confirming…' : 'Confirm subscription'}
    </button>
    {!token && !message && <p className="form-error" role="alert">This confirmation link is invalid or incomplete.</p>}
  </PublicConsentFrame>
}

export function MarketingUnsubscribePage() {
  const token = actionTokenFromFragment()
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function unsubscribe() {
    setBusy(true)
    setError('')
    try {
      const { data } = await api.post<{ message: string }>('/public/unsubscribe', { token })
      setMessage(data.message)
      clearActionTokenFromAddressBar()
    } catch {
      setError('This unsubscribe link is invalid or no longer available. Contact the organization to update your preference.')
    } finally {
      setBusy(false)
    }
  }

  return <PublicConsentFrame title="Unsubscribe from marketing email">
    <p className="muted">You can stop marketing emails from this organization. This does not change account or service-related messages.</p>
    {message && <p className="inline-message" role="status">{message}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    <button className="button-primary auth-submit" onClick={() => void unsubscribe()} disabled={busy || !token || Boolean(message)}>
      {busy ? 'Updating…' : 'Confirm unsubscribe'}
    </button>
    {!token && !message && <p className="form-error" role="alert">This unsubscribe link is invalid or incomplete.</p>}
  </PublicConsentFrame>
}

export function MarketingConsentCard({ organizationId, customerId, email }: {
  organizationId: string
  customerId: string
  email: string | null
}) {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const role = user?.organizations.find(item => item.id === organizationId)?.role
  const canManage = role === 'owner' || role === 'admin'
  const consent = useQuery({
    queryKey: ['customer-marketing-consent', organizationId, customerId],
    queryFn: async () => (await api.get<ConsentState>(`/organizations/${organizationId}/customers/${customerId}/marketing-consent`)).data,
    enabled: Boolean(organizationId && customerId),
  })
  const events = useQuery({
    queryKey: ['customer-marketing-consent-events', organizationId, customerId],
    queryFn: async () => (await api.get<ConsentEvent[]>(`/organizations/${organizationId}/customers/${customerId}/marketing-consent/events`)).data,
    enabled: Boolean(organizationId && customerId),
  })

  async function recordVerifiedConsent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setMessage('')
    const formElement = event.currentTarget
    const form = new FormData(formElement)
    setBusy(true)
    try {
      await api.post(`/organizations/${organizationId}/customers/${customerId}/marketing-consent/staff-record`, {
        source: String(form.get('consentSource')),
        occurred_at: new Date(String(form.get('consentedAt'))).toISOString(),
        policy_version: 'marketing-email-v1',
        evidence_reference: String(form.get('consentEvidence')).trim(),
      })
      setMessage('Verified consent recorded.')
      formElement.reset()
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['customer-marketing-consent', organizationId, customerId] }),
        queryClient.invalidateQueries({ queryKey: ['customer-marketing-consent-events', organizationId, customerId] }),
      ])
    } catch {
      setError('Consent could not be recorded. Check the evidence and whether fresh customer confirmation is required.')
    } finally {
      setBusy(false)
    }
  }

  async function recordWithdrawal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setMessage('')
    const formElement = event.currentTarget
    const form = new FormData(formElement)
    setBusy(true)
    try {
      await api.post(`/organizations/${organizationId}/customers/${customerId}/marketing-consent/staff-withdraw`, {
        source: String(form.get('withdrawalSource')),
        occurred_at: new Date(String(form.get('withdrawnAt'))).toISOString(),
        evidence_reference: String(form.get('withdrawalEvidence')).trim(),
      })
      setMessage('Marketing consent withdrawal recorded.')
      formElement.reset()
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['customer-marketing-consent', organizationId, customerId] }),
        queryClient.invalidateQueries({ queryKey: ['customer-marketing-consent-events', organizationId, customerId] }),
      ])
    } catch {
      setError('The withdrawal could not be recorded. Check the evidence and try again.')
    } finally {
      setBusy(false)
    }
  }

  const localNow = new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16)

  return <section className="settings-card marketing-consent-card">
    <h2>Customer marketing email consent</h2>
    {consent.isPending && <p className="muted">Loading consent status…</p>}
    {consent.isError && <p className="form-error" role="alert">Consent status could not be loaded.</p>}
    {consent.data && <dl className="consent-summary">
      <div><dt>Status</dt><dd>{consent.data.consent_status}</dd></div>
      <div><dt>Email</dt><dd>{email || 'No email address'}</dd></div>
      <div><dt>Consent source</dt><dd>{consent.data.consent_source || 'No confirmed consent recorded'}</dd></div>
      <div><dt>Consent date</dt><dd>{consent.data.consented_at ? new Date(consent.data.consented_at).toLocaleString() : '—'}</dd></div>
      <div><dt>Policy version</dt><dd>{consent.data.policy_version || '—'}</dd></div>
      <div><dt>Email suppression</dt><dd>{consent.data.delivery_status}</dd></div>
    </dl>}
    {message && <p className="inline-message" role="status">{message}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {canManage && <div className="consent-actions">
      <form className="settings-form" onSubmit={recordVerifiedConsent}>
        <strong>Record verified consent</strong>
        <label>Evidence source<select name="consentSource" defaultValue="paper_form"><option value="paper_form">Paper form</option><option value="external_form">External form</option><option value="verbal">Verbal record</option><option value="other">Other documented source</option></select></label>
        <label>Consent date and time<input name="consentedAt" type="datetime-local" defaultValue={localNow} required /></label>
        <label>Evidence reference<input name="consentEvidence" maxLength={240} placeholder="CRM record or form reference" required /></label>
        <button className="button-secondary" disabled={busy || !email || consent.data?.consent_status === 'unsubscribed'}>Record verified consent</button>
        <span className="field-help">Requires evidence, source, timestamp, and policy version. Previously unsubscribed customers must confirm again themselves.</span>
      </form>
      <form className="settings-form" onSubmit={recordWithdrawal}>
        <strong>Record a customer withdrawal</strong>
        <label>Withdrawal source<select name="withdrawalSource" defaultValue="customer_request"><option value="customer_request">Customer request</option><option value="support_record">Support record</option><option value="other">Other documented source</option></select></label>
        <label>Withdrawal date and time<input name="withdrawnAt" type="datetime-local" defaultValue={localNow} required /></label>
        <label>Evidence reference<input name="withdrawalEvidence" maxLength={240} placeholder="Support or request reference" required /></label>
        <button className="button-secondary" disabled={busy}>Record withdrawal</button>
      </form>
    </div>}
    <h3>Consent history</h3>
    {events.isPending && <p className="muted">Loading history…</p>}
    {events.isError && <p className="form-error">Consent history could not be loaded.</p>}
    {events.data?.length === 0 && <p className="muted">No consent events recorded.</p>}
    {events.data?.map(item => <div className="member-row" key={item.id}>
      <span><strong>{item.event_type.replaceAll('_', ' ')}</strong><small>{item.source} · {new Date(item.occurred_at).toLocaleString()}{item.policy_version ? ` · ${item.policy_version}` : ''}</small></span>
      <span>{item.evidence_reference || ''}</span>
    </div>)}
  </section>
}
