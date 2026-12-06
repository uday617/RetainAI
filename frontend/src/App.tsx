import { Activity, ArrowUpRight, BadgePercent, Bell, BrainCircuit, CircleHelp, Download, LayoutDashboard, LogOut, MessageCircle, PieChart, ReceiptText, Send, Settings2, Upload, UsersRound } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { Link, Navigate, NavLink, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { useState, type FormEvent, type ReactNode } from 'react'
import { z } from 'zod'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useAuth } from './context/AuthContext'
import { api } from './services/api'
import { ForgotPasswordPage, LoginPage, RegisterPage, ResetPasswordPage } from './pages/AuthPages'
import { CampaignsPage, OffersPage, PredictionsPage, SegmentsPage, TransactionsPage } from './pages/RetentionPages'
import { AssistantPage, NotificationsPage, SettingsPage } from './pages/WorkspacePages'
import {
  MarketingConsentCard,
  MarketingOptInConfirmationPage,
  MarketingOptInPage,
  MarketingUnsubscribePage,
} from './pages/CustomerConsentPages'

type AnalyticsSummary = {
  segment_id?: string | null
  period: { inactivity_days: number }
  customers: {
    total: number; active: number; eligible_for_churn_rate: number; inactive_churned: number
    at_risk_from_latest_predictions: number; high_risk_from_latest_predictions: number
    latest_prediction_risk_distribution?: { low: number; medium: number; high: number }
    churn_rate: number | null; retention_rate: number | null
  }
  average_customer_lifetime_value?: { amount_cents: number | null; currency: string; definition: string }
  revenue_by_currency: { currency: string; net_revenue_cents: number; revenue_at_risk_cents: number }[]
}
type CustomerRecord = {
  id: string; name: string; email: string | null; status: string; currency: string
  total_purchases: number; total_spent_cents: number; last_purchase_at: string | null
}
type CustomerPageData = { items: CustomerRecord[]; total: number; limit: number; offset: number }
type CustomerImportResult = { imported: number; duplicate_rows: number; errors: { row: number; message: string }[] }

function Protected({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return <main className="page-content"><p className="muted">Loading your workspace…</p></main>
  return user ? children : <Navigate to="/login" replace />
}

function formatMoney(cents: number, currency: string) {
  return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(cents / 100)
}

function Dashboard({ organizationId }: { organizationId: string }) {
  const [months, setMonths] = useState(12)
  const [segmentId, setSegmentId] = useState('')
  const segments = useQuery({
    queryKey: ['analytics-segments', organizationId],
    queryFn: async () => (await api.get<{ id: string; name: string; member_count: number }[]>(`/organizations/${organizationId}/segments`)).data,
    enabled: Boolean(organizationId),
  })
  const summary = useQuery({
    queryKey: ['analytics-summary', organizationId, segmentId],
    queryFn: async () => (await api.get<AnalyticsSummary>(`/organizations/${organizationId}/analytics/summary`, { params: { segment_id: segmentId || undefined } })).data,
    enabled: Boolean(organizationId),
  })
  const trends = useQuery({
    queryKey: ['analytics-trends', organizationId, months, segmentId],
    queryFn: async () => (await api.get<{
      months: { month: string; new_customers: number; net_revenue_cents: number }[]
      churn_history: { month: string; eligible_customers: number | null; churned_customers: number | null; churn_rate: number | null; retention_rate: number | null }[]
      churn_history_available: boolean
      inactivity_days: number
      currency: string
    }>(`/organizations/${organizationId}/analytics/trends`, { params: { months, segment_id: segmentId || undefined } })).data,
    enabled: Boolean(organizationId),
  })
  if (!organizationId) return <main className="page-content"><h1>Choose an organization</h1><p className="muted">Your account is not a member of an organization yet.</p></main>
  const data = summary.data
  const riskDistribution = data?.customers.latest_prediction_risk_distribution ?? { low: 0, medium: 0, high: 0 }
  const riskTotal = riskDistribution.low + riskDistribution.medium + riskDistribution.high
  const revenueAtRisk = data?.revenue_by_currency.reduce((total, item) => total + item.revenue_at_risk_cents, 0) ?? 0
  const revenueCurrency = data?.revenue_by_currency[0]?.currency || data?.average_customer_lifetime_value?.currency || 'USD'
  const isEmpty = data?.customers.total === 0
  return <main className="page-content">
    <div className="page-heading"><div><p className="eyebrow">OVERVIEW</p><h1>Customer health</h1><p className="muted">Retention measures calculated from this organization’s records.</p></div><Link className="button-primary link-button" to="/customers">Manage customers</Link></div>
    {summary.isPending && <section className="empty-panel"><p>Loading organization analytics…</p></section>}
    {summary.isError && <section className="error-panel" role="alert">We couldn’t load analytics. Check the API connection and try again.</section>}
    {data && isEmpty && <section className="empty-panel" aria-labelledby="empty-title"><div className="empty-icon"><UsersRound size={24} /></div><h2 id="empty-title">Your customer data will appear here</h2><p>Add customer records to see live retention measures. This dashboard does not show sample statistics.</p><Link to="/customers" className="button-primary link-button">Add your first customer</Link></section>}
    {data && !isEmpty && <>
      <section className="kpi-grid" aria-label="Customer metrics">
        <Kpi title="Total customers" value={data.customers.total.toLocaleString()} />
        <Kpi title="Active customers" value={data.customers.active.toLocaleString()} />
        <Kpi title="At risk" value={data.customers.at_risk_from_latest_predictions.toLocaleString()} hint="From latest stored predictions" />
        <Kpi title="High risk" value={data.customers.high_risk_from_latest_predictions.toLocaleString()} hint="From latest stored predictions" />
        <Kpi title="Inactivity churn" value={data.customers.churn_rate === null ? '—' : `${(data.customers.churn_rate * 100).toFixed(1)}%`} hint={`${data.customers.inactive_churned} of ${data.customers.eligible_for_churn_rate} eligible · ${data.period.inactivity_days}-day window`} />
        <Kpi title="Retention" value={data.customers.retention_rate === null ? '—' : `${(data.customers.retention_rate * 100).toFixed(1)}%`} />
        <Kpi title="Revenue at risk" value={formatMoney(revenueAtRisk, revenueCurrency)} hint="Trailing 365-day net spend × latest score" />
        <Kpi title="Average customer LTV" value={data.average_customer_lifetime_value?.amount_cents == null ? '—' : formatMoney(data.average_customer_lifetime_value.amount_cents, data.average_customer_lifetime_value.currency)} hint="Recorded net spend per stored customer" />
      </section>
      <section className="analytics-section"><div className="section-heading"><p className="eyebrow">PREDICTIONS</p><h2>Latest risk distribution</h2></div>{(['high', 'medium', 'low'] as const).map(band => <div className="risk-row" key={band}><span className={`risk-label ${band}`}>{band} risk</span><div className="risk-track"><span className={`risk-fill ${band}`} style={{ width: `${riskTotal ? riskDistribution[band] / riskTotal * 100 : 0}%` }} /></div><strong>{riskDistribution[band]}</strong></div>)}{riskTotal === 0 && <p className="field-help">No stored model predictions yet. These bars will use actual latest scores after a registered model is run.</p>}</section>
      <section className="analytics-section"><div className="section-heading chart-heading"><div><p className="eyebrow">TRENDS</p><h2>Customer growth and net revenue</h2></div><div className="chart-filters"><label>Segment<select value={segmentId} onChange={event => setSegmentId(event.target.value)}><option value="">All customers</option>{segments.data?.map(item => <option value={item.id} key={item.id}>{item.name} ({item.member_count})</option>)}</select></label><label>Period<select value={months} onChange={event => setMonths(Number(event.target.value))}><option value={3}>3 months</option><option value={6}>6 months</option><option value={12}>12 months</option><option value={24}>24 months</option></select></label></div></div>{segments.isError && <p className="field-help" role="alert">Segments could not be loaded; showing all customers.</p>}{trends.isPending && <p className="muted">Loading monthly trends…</p>}{trends.isError && <p className="field-help">Monthly trends could not be loaded.</p>}{trends.data && <div className="trend-grid"><div><p>New customers</p><ResponsiveContainer width="100%" height={220}><BarChart data={trends.data.months} margin={{ top: 8, right: 8, bottom: 0, left: -18 }}><CartesianGrid strokeDasharray="3 3" vertical={false} /><XAxis dataKey="month" tick={{ fontSize: 9 }} /><YAxis allowDecimals={false} tick={{ fontSize: 9 }} /><Tooltip /><Bar dataKey="new_customers" fill="#4d9276" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></div><div><p>Net revenue · {trends.data.currency}</p><ResponsiveContainer width="100%" height={220}><LineChart data={trends.data.months} margin={{ top: 8, right: 8, bottom: 0, left: 8 }}><CartesianGrid strokeDasharray="3 3" vertical={false} /><XAxis dataKey="month" tick={{ fontSize: 9 }} /><YAxis tick={{ fontSize: 9 }} /><Tooltip formatter={value => formatMoney(Number(value), trends.data?.currency || 'USD')} /><Line type="monotone" dataKey="net_revenue_cents" stroke="#286d57" strokeWidth={2} dot={false} /></LineChart></ResponsiveContainer></div></div>}<p className="field-help">Customers are counted by record creation month. Revenue is successful net transaction value and is not combined across currencies. A selected segment applies its current members to historical records; past segment membership is not reconstructed.</p></section>
      <section className="analytics-section"><div className="section-heading"><div><p className="eyebrow">HISTORICAL RETENTION</p><h2>Churn and retention over time</h2></div></div>{trends.data?.churn_history_available ? <ResponsiveContainer width="100%" height={240}><LineChart data={trends.data.churn_history} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}><CartesianGrid strokeDasharray="3 3" vertical={false} /><XAxis dataKey="month" tick={{ fontSize: 9 }} /><YAxis domain={[0, 1]} tick={{ fontSize: 9 }} tickFormatter={value => `${Math.round(Number(value) * 100)}%`} /><Tooltip formatter={value => `${(Number(value) * 100).toFixed(1)}%`} /><Line type="monotone" dataKey="churn_rate" name="Churn" stroke="#c65f53" strokeWidth={2} connectNulls={false} /><Line type="monotone" dataKey="retention_rate" name="Retention" stroke="#286d57" strokeWidth={2} connectNulls={false} /></LineChart></ResponsiveContainer> : <div className="empty-panel compact"><h2>{segmentId ? 'Segment history is not available' : 'Historical snapshots are accumulating'}</h2><p>{segmentId ? 'Churn history is organization-wide because past segment membership is not reconstructed. Choose All customers to view the organization trend.' : 'The first daily snapshot is recorded automatically. Trends will appear after snapshots with eligible customers have been collected; earlier history is not fabricated.'}</p></div>}<p className="field-help">Monthly values use the latest daily snapshot in each month and the organization’s configured {trends.data?.inactivity_days ?? data.period.inactivity_days}-day inactivity window. Snapshots began when this feature was deployed; no historical backfill is claimed.</p></section>
      <section className="analytics-section"><div className="section-heading"><div><p className="eyebrow">REVENUE</p><h2>Net revenue by currency</h2></div></div><div className="revenue-list">{data.revenue_by_currency.length ? data.revenue_by_currency.map(row => <div className="revenue-row" key={row.currency}><span>{row.currency}</span><strong>{formatMoney(row.net_revenue_cents, row.currency)}</strong><span className="muted">Revenue at risk {formatMoney(row.revenue_at_risk_cents, row.currency)}</span></div>) : <p className="muted">No successful purchases recorded.</p>}</div><p className="field-help">Churn here means no successful purchase in the selected inactivity window among customers registered before that window.</p></section>
    </>}
    <footer className="page-footer">RetainAI · Organization data only</footer>
  </main>
}

function Kpi({ title, value, hint }: { title: string; value: string; hint?: string }) {
  return <article className="kpi-card"><p>{title}</p><strong>{value}</strong>{hint && <span>{hint}</span>}</article>
}

function CustomersPage({ organizationId }: { organizationId: string }) {
  const { user } = useAuth()
  const role = user?.organizations.find(item => item.id === organizationId)?.role
  const canWrite = role === 'owner' || role === 'admin' || role === 'analyst'
  const [search, setSearch] = useState('')
  const [showForm, setShowForm] = useState(false)
  const [formError, setFormError] = useState('')
  const [csvFile, setCsvFile] = useState<File | null>(null)
  const [csvResult, setCsvResult] = useState<CustomerImportResult | null>(null)
  const [csvError, setCsvError] = useState('')
  const [csvBusy, setCsvBusy] = useState(false)
  const [exportBusy, setExportBusy] = useState(false)
  const [busy, setBusy] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const customers = useQuery({
    queryKey: ['customers', organizationId, search, refreshKey],
    queryFn: async () => (await api.get<CustomerPageData>(`/organizations/${organizationId}/customers`, { params: { search: search || undefined } })).data,
    enabled: Boolean(organizationId),
  })
  async function addCustomer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setFormError('')
    const form = new FormData(event.currentTarget)
    const name = String(form.get('name') || '').trim()
    const email = String(form.get('email') || '').trim()
    const parsed = z.object({ name: z.string().min(1).max(160), email: z.email().optional().or(z.literal('')) }).safeParse({ name, email })
    if (!parsed.success) { setFormError('Enter a name and a valid email address.'); return }
    setBusy(true)
    try {
      await api.post(`/organizations/${organizationId}/customers`, { name, email: email || null })
      setRefreshKey(value => value + 1); setShowForm(false)
    } catch { setFormError('The customer could not be saved. The email may already exist in this organization.') }
    finally { setBusy(false) }
  }
  async function archiveCustomer(customerId: string) {
    if (!organizationId) return
    await api.delete(`/organizations/${organizationId}/customers/${customerId}`)
    setRefreshKey(value => value + 1)
  }
  async function importCustomers(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    setCsvError('')
    setCsvResult(null)
    if (!csvFile) {
      setCsvError('Choose a CSV file to import.')
      return
    }
    if (csvFile.size > 5 * 1024 * 1024) {
      setCsvError('The CSV file must be 5 MB or smaller.')
      return
    }
    const body = new FormData()
    body.append('file', csvFile)
    setCsvBusy(true)
    try {
      const { data } = await api.post<CustomerImportResult>(`/organizations/${organizationId}/customers/import`, body, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      setCsvResult(data)
      setCsvFile(null)
      form.reset()
      if (data.imported > 0) setRefreshKey(value => value + 1)
    } catch {
      setCsvError('The CSV could not be imported. Check that it is UTF-8, has a name column, and contains valid customer data.')
    } finally {
      setCsvBusy(false)
    }
  }
  async function exportCustomers() {
    setCsvError('')
    setExportBusy(true)
    try {
      const { data } = await api.get<Blob>(`/organizations/${organizationId}/customers/export`, { responseType: 'blob' })
      const url = URL.createObjectURL(data)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = 'retainai-customers.csv'
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch {
      setCsvError('Customers could not be exported. Try again.')
    } finally {
      setExportBusy(false)
    }
  }
  return <main className="page-content">
    <div className="page-heading"><div><p className="eyebrow">CUSTOMER DATA</p><h1>Customers</h1><p className="muted">Search and manage customers in your current organization.</p></div><button className="button-primary" onClick={() => setShowForm(value => !value)}>{showForm ? 'Close form' : 'Add customer'}</button></div>
    {showForm && <form className="customer-form" onSubmit={addCustomer}><label>Name<input name="name" maxLength={160} required /></label><label>Email<input name="email" type="email" /></label><button className="button-primary" disabled={busy}>{busy ? 'Saving…' : 'Save customer'}</button>{formError && <p className="form-error" role="alert">{formError}</p>}</form>}
    <section className="customer-tools" aria-label="Customer CSV tools">
      <form className="csv-import-form" onSubmit={importCustomers}>
        <label htmlFor="customer-csv">Import customers from CSV</label>
        <input id="customer-csv" type="file" accept=".csv,text/csv" disabled={!canWrite} onChange={event => { setCsvFile(event.target.files?.[0] ?? null); setCsvResult(null); setCsvError('') }} />
        <button className="button-primary" disabled={csvBusy || !csvFile || !canWrite}><Upload size={14} />{csvBusy ? 'Importing…' : 'Import CSV'}</button>
        <span className="field-help">{canWrite ? <>UTF-8 CSV with a required <code>name</code> column; optional email, phone, external_id, and registered_at. Maximum 5 MB and 5,000 rows.</> : 'Your organization role is read-only; ask an admin or analyst to import customer data.'}</span>
      </form>
      <button className="button-secondary csv-export-button" onClick={() => void exportCustomers()} disabled={exportBusy}>
        <Download size={14} />{exportBusy ? 'Preparing export…' : 'Export customers'}
      </button>
      {csvError && <p className="form-error" role="alert">{csvError}</p>}
      {csvResult && <div className="csv-import-result" role="status">
        <strong>Import complete</strong>
        <span>{csvResult.imported} customer{csvResult.imported === 1 ? '' : 's'} imported · {csvResult.duplicate_rows} duplicate row{csvResult.duplicate_rows === 1 ? '' : 's'} skipped · {csvResult.errors.length} row{csvResult.errors.length === 1 ? '' : 's'} with errors</span>
        {csvResult.errors.length > 0 && <ul>{csvResult.errors.map((item, index) => <li key={`${item.row}-${index}`}>Row {item.row}: {item.message}</li>)}</ul>}
      </div>}
    </section>
    <label className="search-field">Search customers<input value={search} onChange={event => setSearch(event.target.value)} placeholder="Name, email, or external ID" /></label>
    {customers.isPending && <section className="table-state">Loading customers…</section>}
    {customers.isError && <section className="error-panel" role="alert">Couldn’t load customers. Try again in a moment.</section>}
    {customers.data && customers.data.items.length === 0 && <section className="empty-panel compact"><UsersRound size={22} /><h2>{search ? 'No matches' : 'No customers yet'}</h2><p>{search ? 'Try another search.' : 'Add a customer to begin building your retention workspace.'}</p></section>}
    {customers.data && customers.data.items.length > 0 && <div className="table-wrap"><table><thead><tr><th>Customer</th><th>Status</th><th>Purchases</th><th>Net spend</th><th>Last purchase</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{customers.data.items.map(customer => <tr key={customer.id}><td><Link className="customer-link" to={`/customers/${customer.id}`}><strong>{customer.name}</strong></Link><span className="table-secondary">{customer.email || 'No email'}</span></td><td><span className={`status-pill ${customer.status}`}>{customer.status}</span></td><td>{customer.total_purchases}</td><td>{customer.total_spent_cents ? formatMoney(customer.total_spent_cents, customer.currency) : '—'}</td><td>{customer.last_purchase_at ? new Date(customer.last_purchase_at).toLocaleDateString() : '—'}</td><td><button className="text-button" onClick={() => void archiveCustomer(customer.id)} disabled={customer.status === 'archived'}>Archive</button></td></tr>)}</tbody></table></div>}
  </main>
}

function CustomerDetailsPage({ organizationId }: { organizationId: string }) {
  const { customerId } = useParams()
  const customer = useQuery({ queryKey: ['customer', organizationId, customerId], queryFn: async () => (await api.get<CustomerRecord & { phone: string | null; external_id: string | null; registered_at: string | null; created_at: string }>(`/organizations/${organizationId}/customers/${customerId}`)).data, enabled: Boolean(organizationId && customerId) })
  const events = useQuery({ queryKey: ['customer-events', organizationId, customerId], queryFn: async () => (await api.get<{ items: { id: string; event_type: string; occurred_at: string; metadata: Record<string, unknown> }[] }>(`/organizations/${organizationId}/customers/${customerId}/events`)).data.items, enabled: Boolean(organizationId && customerId) })
  const transactions = useQuery({ queryKey: ['customer-transactions', organizationId, customerId], queryFn: async () => (await api.get<{ items: { id: string; amount_cents: number; net_amount_cents: number; currency: string; status: string; purchase_at: string; product_name: string | null }[] }>(`/organizations/${organizationId}/customers/${customerId}/transactions`)).data.items, enabled: Boolean(organizationId && customerId) })
  if (customer.isPending) return <main className="page-content"><section className="table-state">Loading customer…</section></main>
  if (customer.isError || !customer.data) return <main className="page-content"><section className="error-panel" role="alert">Customer not found in this organization. <Link to="/customers">Return to customers</Link></section></main>
  return <main className="page-content"><div className="page-heading"><div><p className="eyebrow">CUSTOMER RECORD</p><h1>{customer.data.name}</h1><p className="muted">{customer.data.email || 'No email'} · <span className={`status-pill ${customer.data.status}`}>{customer.data.status}</span></p></div><Link className="button-primary link-button" to="/customers">Back to customers</Link></div><section className="kpi-grid"><Kpi title="Net spend" value={formatMoney(customer.data.total_spent_cents, customer.data.currency)} /><Kpi title="Successful purchases" value={String(customer.data.total_purchases)} /><Kpi title="Last purchase" value={customer.data.last_purchase_at ? new Date(customer.data.last_purchase_at).toLocaleDateString() : 'No purchase yet'} /></section>
    <MarketingConsentCard organizationId={organizationId} customerId={customerId || ''} email={customer.data.email} />
    <section className="settings-card"><h2>Purchase history</h2>{transactions.isPending && <p className="muted">Loading transactions…</p>}{transactions.isError && <p className="form-error">Could not load transaction history.</p>}{transactions.data?.length === 0 && <p className="muted">No transactions recorded.</p>}{transactions.data?.map(item => <div className="member-row" key={item.id}><span><strong>{item.product_name || 'Purchase'}</strong><small>{new Date(item.purchase_at).toLocaleString()} · {item.status}</small></span><span>{formatMoney(item.net_amount_cents, item.currency)}</span></div>)}</section>
    <section className="settings-card"><h2>Activity timeline</h2>{events.isPending && <p className="muted">Loading activity…</p>}{events.isError && <p className="form-error">Could not load activity history.</p>}{events.data?.length === 0 && <p className="muted">No activity recorded.</p>}{events.data?.map(event => <div className="member-row" key={event.id}><span><strong>{event.event_type.replaceAll('_', ' ')}</strong><small>{new Date(event.occurred_at).toLocaleString()}</small></span><span>{Object.keys(event.metadata).length ? JSON.stringify(event.metadata) : ''}</span></div>)}</section></main>
}

function Layout() {
  const { user, signOut } = useAuth()
  const navigate = useNavigate()
  const [activeOrganizationId, setActiveOrganizationId] = useState(user?.organizations[0]?.id ?? '')
  const organization = user?.organizations.find(item => item.id === activeOrganizationId) ?? user?.organizations[0]
  const organizationId = organization?.id ?? ''
  async function logout() { await signOut(); navigate('/login', { replace: true }) }
  return <div className="app-shell">
    <aside className="sidebar">
      <Link className="brand" to="/" aria-label="RetainAI home"><span className="brand-mark">R</span><span>retain<span className="brand-ai">ai</span></span></Link>
      <p className="nav-label">WORKSPACE</p>
      <nav aria-label="Main navigation">
        <NavLink end to="/" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><LayoutDashboard size={17} /> Overview</NavLink>
        <NavLink to="/customers" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><UsersRound size={17} /> Customers</NavLink>
        <NavLink to="/transactions" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><ReceiptText size={17} /> Transactions</NavLink>
        <NavLink to="/segments" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><PieChart size={17} /> Segments</NavLink>
        <NavLink to="/predictions" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><BrainCircuit size={17} /> Predictions</NavLink>
        <NavLink to="/campaigns" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><Send size={17} /> Campaigns</NavLink>
        <NavLink to="/offers" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><BadgePercent size={17} /> Offers</NavLink>
        <NavLink to="/assistant" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><MessageCircle size={17} /> Assistant</NavLink>
        <NavLink to="/notifications" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><Bell size={17} /> Notifications</NavLink>
        <NavLink to="/settings" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><Settings2 size={17} /> Settings</NavLink>
      </nav>
      <div className="sidebar-bottom"><CircleHelp size={16} /><span>Organization data only</span></div>
    </aside>
    <div className="main-column">
      <header className="topbar">{(user?.organizations.length ?? 0) > 1 ? <label className="org-select-label"><span className="sr-only">Current organization</span><select className="org-select" value={organizationId} onChange={event => setActiveOrganizationId(event.target.value)}>{user?.organizations.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}</select></label> : <span className="org-name"><span className="org-dot" />{organization?.name || 'Organization'}</span>}<span className="user-name">{user?.name}</span><button className="icon-button" onClick={() => void logout()} aria-label="Sign out" title="Sign out"><LogOut size={16} /></button></header>
      <Routes>
        <Route path="/" element={<Dashboard organizationId={organizationId} />} />
        <Route path="/customers" element={<CustomersPage organizationId={organizationId} />} />
        <Route path="/customers/:customerId" element={<CustomerDetailsPage organizationId={organizationId} />} />
        <Route path="/transactions" element={<TransactionsPage organizationId={organizationId} />} />
        <Route path="/segments" element={<SegmentsPage organizationId={organizationId} />} />
        <Route path="/campaigns" element={<CampaignsPage organizationId={organizationId} />} />
        <Route path="/offers" element={<OffersPage organizationId={organizationId} />} />
        <Route path="/predictions" element={<PredictionsPage organizationId={organizationId} />} />
        <Route path="/assistant" element={<AssistantPage organizationId={organizationId} />} />
        <Route path="/notifications" element={<NotificationsPage organizationId={organizationId} />} />
        <Route path="/settings" element={<SettingsPage organizationId={organizationId} />} />
        <Route path="*" element={<main className="page-content"><h1>Page not found</h1><Link to="/">Return to dashboard</Link></main>} />
      </Routes>
    </div>
    <span className="build-status"><span /><Activity size={13} /> Connected workspace <ArrowUpRight size={13} /></span>
  </div>
}

export default function App() {
  return <Routes><Route path="/login" element={<LoginPage />} /><Route path="/register" element={<RegisterPage />} /><Route path="/forgot-password" element={<ForgotPasswordPage />} /><Route path="/reset-password" element={<ResetPasswordPage />} /><Route path="/marketing-opt-in/:organizationId" element={<MarketingOptInPage />} /><Route path="/marketing-confirmation" element={<MarketingOptInConfirmationPage />} /><Route path="/unsubscribe" element={<MarketingUnsubscribePage />} /><Route path="*" element={<Protected><Layout /></Protected>} /></Routes>
}
