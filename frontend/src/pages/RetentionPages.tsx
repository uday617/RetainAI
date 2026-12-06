import { useQuery } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { api } from '../services/api'
import '../retention.css'

type Segment = { id: string; name: string; description: string | null; rule: Record<string, unknown>; member_count: number }
type Campaign = { id: string; segment_id: string | null; name: string; objective: string; status: string; channel: string; delivery_enabled?: boolean }
type CampaignAnalytics = { targeted: number; eligible: number; excluded: number; suppressed_by_reason: Record<string, number>; queued: number; sending: number; accepted: number; delivered: number; bounced?: number; failed: number; delivery_enabled?: boolean; delivery_mode?: string; delivery_attempts?: number; offer_attributed_revenue_cents: number; offer_attributed_transaction_count: number; ambiguous_transactions_excluded: number; attribution_note: string; incremental_revenue_cents: number | null; incremental_revenue_note: string; revenue_currency: string | null }
type CampaignExperiment = { id: string; campaign_id: string; control_percentage: number; outcome_window_days: number; transaction_data_complete_through: string | null; transaction_data_source: string | null }
type ExperimentAssignment = { id: string; customer_id: string; variant: 'treatment' | 'control'; assignment_bucket: number; assigned_at: string }
type ExperimentArm = { assigned: number; retained: number | null; retention_rate: number | null; net_revenue_cents: number | null; average_net_revenue_cents: number | null }
type ExperimentReport = { outcome_data_available: boolean; outcome_unavailable_reason: string | null; revenue_currency: string | null; revenue_lift_unavailable_reason: string | null; treatment: ExperimentArm; control: ExperimentArm; incremental_retention_lift_percentage_points: number | null; incremental_revenue_cents: number | null; incremental_revenue_note: string; retention_statistics: { method: string; confidence_level: number; difference_percentage_points: number; confidence_interval_lower_percentage_points: number; confidence_interval_upper_percentage_points: number; significance_alpha: number; p_value: number | null; significance_status: 'significant' | 'not_significant' | 'insufficient_expected_counts'; minimum_expected_cell_count: number; note: string } | null; retention_sample_size_plan: { assumed_control_retention_rate: number | null; minimum_detectable_effect_percentage_points: number; significance_alpha: number; target_power: number; recommended_treatment: number | null; recommended_control: number | null; current_treatment: number; current_control: number; status: 'assumption_required' | 'assumption_invalid' | 'below_target' | 'target_reached'; note: string } }
type Prediction = { id: string; customer_id: string; probability: number; risk_band: string; model_version: string; predicted_at: string; explanation: { limitation?: string; factors?: { feature: string; probability_change_if_set_to_training_median: number }[] } }
type Offer = { id: string; campaign_id: string; code: string; name: string; discount_type: string; discount_value: number; currency: string; starts_at: string; expires_at: string; max_redemptions: number | null; max_per_customer: number }
type Transaction = { id: string; customer_id: string; amount_cents: number; refunded_cents: number; net_amount_cents: number; currency: string; status: string; product_name: string | null; purchase_at: string }

function formatMoney(cents: number, currency: string) {
  return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(cents / 100)
}

function responseStatus(error: unknown) {
  return (error as { response?: { status?: number } } | null)?.response?.status
}

function CampaignExperimentPanel({ organizationId, campaign, onClose }: { organizationId: string; campaign: Campaign; onClose: () => void }) {
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [assignmentOffset, setAssignmentOffset] = useState(0)
  const [baselinePercent, setBaselinePercent] = useState('')
  const [minimumEffect, setMinimumEffect] = useState('10')
  const base = `/organizations/${organizationId}/campaigns/${campaign.id}`
  const experiment = useQuery({ queryKey: ['campaign-experiment', organizationId, campaign.id], queryFn: async () => (await api.get<CampaignExperiment>(`${base}/experiment`)).data, enabled: Boolean(organizationId) })
  const baseline = baselinePercent === '' ? undefined : Number(baselinePercent) / 100
  const effect = Number(minimumEffect) || 10
  const report = useQuery({
    queryKey: ['campaign-experiment-report', organizationId, campaign.id, baseline, effect],
    queryFn: async () => (await api.get<ExperimentReport>(`${base}/experiment/report`, { params: { assumed_control_retention_rate: baseline, minimum_detectable_effect_percentage_points: effect } })).data,
    enabled: Boolean(experiment.data),
  })
  const assignments = useQuery({
    queryKey: ['campaign-experiment-assignments', organizationId, campaign.id, assignmentOffset],
    queryFn: async () => (await api.get<ExperimentAssignment[]>(`${base}/experiment/assignments`, { params: { limit: 50, offset: assignmentOffset } })).data,
    enabled: Boolean(experiment.data),
  })
  const analytics = useQuery({
    queryKey: ['campaign-experiment-attribution', organizationId, campaign.id],
    queryFn: async () => (await api.get<CampaignAnalytics>(`${base}/analytics`)).data,
    enabled: Boolean(experiment.data),
  })

  async function createExperiment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setMessage(''); setBusy(true)
    const values = new FormData(event.currentTarget)
    try {
      await api.post(`${base}/experiment`, { control_percentage: Number(values.get('controlPercentage')), outcome_window_days: Number(values.get('outcomeWindowDays')) })
      await experiment.refetch()
      setMessage('Experiment configured. Launch the campaign to assign eligible customers.')
    } catch { setMessage('Experiment could not be configured. It must be an email campaign that has not launched.') }
    finally { setBusy(false) }
  }

  async function attestCoverage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setMessage(''); setBusy(true)
    const values = new FormData(event.currentTarget)
    try {
      await api.post(`${base}/experiment/outcome-coverage`, { complete_through: new Date(String(values.get('completeThrough'))).toISOString(), source: String(values.get('source')).trim() })
      await Promise.all([experiment.refetch(), report.refetch()])
      setMessage('Transaction and refund coverage attestation recorded.')
    } catch { setMessage('Coverage was not recorded. The campaign must be complete, all outcome windows must have elapsed, and delivery must be resolved.') }
    finally { setBusy(false) }
  }

  const missingExperiment = responseStatus(experiment.error) === 404
  const stats = report.data?.retention_statistics
  const plan = report.data?.retention_sample_size_plan

  return <section className="analytics-section" aria-label={`${campaign.name} experiment`}>
    <div className="section-heading"><div><h2>Randomized holdout experiment</h2><p className="muted">Campaign status: {campaign.status}. Offer attribution and experiment estimates are separate.</p></div><button className="text-button" onClick={onClose}>Close</button></div>
    {message && <p className="inline-message" role="status">{message}</p>}
    {experiment.isPending && <p className="muted">Loading experiment…</p>}
    {experiment.isError && !missingExperiment && <p className="form-error" role="alert">Experiment status could not be loaded.</p>}
    {missingExperiment && ['draft', 'scheduled'].includes(campaign.status) && campaign.channel === 'email' && <>
      <p>No experiment is configured. Set this up before launching; the assignment is fixed at launch.</p>
      <form className="customer-form" onSubmit={createExperiment}>
        <label>Control group (%)<input name="controlPercentage" type="number" min="1" max="50" defaultValue="10" required /></label>
        <label>Outcome window (days)<input name="outcomeWindowDays" type="number" min="1" max="365" defaultValue="30" required /></label>
        <button className="button-primary" disabled={busy}>{busy ? 'Saving…' : 'Configure experiment'}</button>
      </form>
      <p className="field-help">Only currently eligible, consented customers are randomized. Control customers are not queued for campaign delivery.</p>
    </>}
    {missingExperiment && (!['draft', 'scheduled'].includes(campaign.status) || campaign.channel !== 'email') && <p className="muted">No experiment is configured. Experiments must be set up on an email campaign before launch.</p>}
    {experiment.data && <>
      <div className="settings-card">
        <h3>Configuration and assignment</h3>
        <p>{experiment.data.control_percentage}% control · {100 - experiment.data.control_percentage}% treatment · {experiment.data.outcome_window_days}-day fixed outcome window</p>
        {report.data && <p>{report.data.treatment.assigned} treatment assignments · {report.data.control.assigned} control assignments</p>}
        {experiment.data.transaction_data_complete_through && <p>Outcome coverage attested through {new Date(experiment.data.transaction_data_complete_through).toLocaleString()} ({experiment.data.transaction_data_source})</p>}
        {assignments.isPending && <p className="muted">Loading assignments…</p>}
        {assignments.isError && <p className="form-error">Assignments could not be loaded.</p>}
        {assignments.data && <>
          <div className="table-wrap"><table><thead><tr><th>Customer</th><th>Assignment</th><th>Assigned</th></tr></thead><tbody>{assignments.data.map(row => <tr key={row.id}><td>{row.customer_id}</td><td>{row.variant}</td><td>{new Date(row.assigned_at).toLocaleString()}</td></tr>)}</tbody></table></div>
          <div className="section-heading"><button className="text-button" disabled={assignmentOffset === 0} onClick={() => setAssignmentOffset(offset => Math.max(0, offset - 50))}>Previous assignments</button><span className="muted">Showing {assignmentOffset + 1}–{assignmentOffset + assignments.data.length}</span><button className="text-button" disabled={assignments.data.length < 50} onClick={() => setAssignmentOffset(offset => offset + 50)}>Next assignments</button></div>
        </>}
      </div>

      {campaign.status === 'completed' && <form className="customer-form" onSubmit={attestCoverage}>
        <h3>Attest complete outcome data</h3>
        <label>Transaction and refund data complete through<input name="completeThrough" type="datetime-local" required /></label>
        <label>Coverage source<input name="source" minLength={3} maxLength={120} placeholder="Ledger or export reference" required /></label>
        <button className="button-secondary" disabled={busy}>{busy ? 'Recording…' : 'Record coverage attestation'}</button>
        <p className="field-help">Only attest after every assigned customer's full follow-up window is present in the transaction and refund ledger.</p>
      </form>}

      {report.isPending && <p className="muted">Loading experiment results…</p>}
      {report.isError && <p className="form-error">Experiment results could not be loaded.</p>}
      {report.data && <section className="settings-card" aria-label="Experiment results">
        <h3>Results</h3>
        {!report.data.outcome_data_available && <p className="inline-message" role="status">Results pending: {report.data.outcome_unavailable_reason || 'Required outcome data is not complete.'} Retention and revenue outcomes are null, not zero.</p>}
        {report.data.outcome_data_available && <>
          <p>Treatment retention: {report.data.treatment.retained}/{report.data.treatment.assigned} ({((report.data.treatment.retention_rate || 0) * 100).toFixed(1)}%)</p>
          <p>Control retention: {report.data.control.retained}/{report.data.control.assigned} ({((report.data.control.retention_rate || 0) * 100).toFixed(1)}%)</p>
          {stats && <div>
            <p>Observed retention difference: {stats.difference_percentage_points.toFixed(2)} percentage points (95% CI {stats.confidence_interval_lower_percentage_points.toFixed(2)} to {stats.confidence_interval_upper_percentage_points.toFixed(2)}).</p>
            {stats.significance_status === 'insufficient_expected_counts' ? <p>Statistical significance not reported: insufficient expected counts (minimum expected cell {stats.minimum_expected_cell_count}; 5 required).</p> : <p>{stats.significance_status === 'significant' ? 'Statistically significant' : 'Not statistically significant'} at α={stats.significance_alpha.toFixed(2)} (two-sided p={stats.p_value?.toFixed(4)}). This does not by itself establish causality.</p>}
            <p className="field-help">{stats.note}</p>
          </div>}
          <p>Estimated incremental revenue: {report.data.incremental_revenue_cents === null ? report.data.revenue_lift_unavailable_reason || 'unavailable' : report.data.revenue_currency ? formatMoney(report.data.incremental_revenue_cents, report.data.revenue_currency) : 'currency unavailable'}.</p>
          <p className="field-help">{report.data.incremental_revenue_note} Revenue confidence intervals and significance are not estimated.</p>
        </>}

        <div className="settings-card">
          <h4>Retention sample-size planning</h4>
          <form className="customer-form" onSubmit={event => event.preventDefault()}>
            <label>Assumed control retention (%)<input type="number" min="1" max="99" value={baselinePercent} onChange={event => setBaselinePercent(event.target.value)} placeholder="Enter an assumption" /></label>
            <label>Minimum detectable improvement (percentage points)<input type="number" min="1" max="50" value={minimumEffect} onChange={event => setMinimumEffect(event.target.value)} /></label>
          </form>
          {plan?.status === 'assumption_required' && <p className="muted">Enter a baseline retention assumption to calculate a planning target. No baseline is assumed for you.</p>}
          {plan?.status === 'assumption_invalid' && <p className="form-error">That baseline plus improvement is outside the valid 0–100% range; adjust the assumptions.</p>}
          {plan && plan.recommended_control !== null && <p>{plan.current_treatment}/{plan.recommended_treatment} treatment and {plan.current_control}/{plan.recommended_control} control assignments. {plan.status === 'target_reached' ? 'The approximate planning target is reached.' : 'The approximate planning target is not yet reached.'}</p>}
          {plan && <p className="field-help">{plan.note} Assumptions: {plan.assumed_control_retention_rate === null ? 'none entered' : `${(plan.assumed_control_retention_rate * 100).toFixed(1)}% control retention`}, {plan.minimum_detectable_effect_percentage_points} percentage-point improvement, {(plan.target_power * 100).toFixed(0)}% target power, α={plan.significance_alpha.toFixed(2)}.</p>}
        </div>

        <div className="settings-card" aria-label="Revenue attribution comparison">
          <h4>Revenue views (kept separate)</h4>
          {analytics.data ? <p>Offer-attributed net revenue: {analytics.data.revenue_currency ? formatMoney(analytics.data.offer_attributed_revenue_cents, analytics.data.revenue_currency) : '—'} across {analytics.data.offer_attributed_transaction_count} explicitly linked transaction(s).</p> : <p className="muted">Loading offer attribution…</p>}
          <p>Experiment incremental revenue: {report.data.incremental_revenue_cents === null ? 'pending or unavailable' : report.data.revenue_currency ? formatMoney(report.data.incremental_revenue_cents, report.data.revenue_currency) : 'currency unavailable'}.</p>
          {analytics.data && <p className="field-help">{analytics.data.attribution_note} Offer-attributed revenue is descriptive and does not establish incremental impact.</p>}
        </div>
      </section>}
    </>}
  </section>
}

export function SegmentsPage({ organizationId }: { organizationId: string }) {
  const [refreshKey, setRefreshKey] = useState(0)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [viewingMembers, setViewingMembers] = useState<string | null>(null)
  const members = useQuery({ queryKey: ['segment-members', organizationId, viewingMembers], queryFn: async () => (await api.get<{ items: { id: string; name: string; email: string | null }[] }>(`/organizations/${organizationId}/segments/${viewingMembers}/members`)).data.items, enabled: Boolean(viewingMembers) })
  const segments = useQuery({ queryKey: ['segments', organizationId, refreshKey], queryFn: async () => (await api.get<Segment[]>(`/organizations/${organizationId}/segments`)).data, enabled: Boolean(organizationId) })
  async function createSegment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setMessage('')
    const form = event.currentTarget
    const values = new FormData(event.currentTarget)
    setBusy(true)
    try {
      await api.post(`/organizations/${organizationId}/segments`, { name: String(values.get('name')).trim(), description: String(values.get('description')).trim() || null, rule: { status: 'active', inactive_days_at_least: Number(values.get('inactiveDays')) || undefined, min_total_spend_cents: Number(values.get('minSpend')) || undefined } })
      form.reset(); setRefreshKey(key => key + 1); setMessage('Segment saved. Refresh it to update membership.')
    } catch { setMessage('Segment could not be saved. Names must be unique within this organization.') }
    finally { setBusy(false) }
  }
  async function refreshSegment(segmentId: string) {
    try { const result = (await api.post<{ matched: number; entered: number; exited: number }>(`/organizations/${organizationId}/segments/${segmentId}/refresh`)).data; setMessage(`${result.matched} matched · ${result.entered} entered · ${result.exited} exited.`); setRefreshKey(key => key + 1) }
    catch { setMessage('Segment membership could not be refreshed.') }
  }
  return <main className="page-content"><div className="page-heading"><div><p className="eyebrow">AUDIENCES</p><h1>Customer segments</h1><p className="muted">Build transparent rule-based groups from this organization’s purchase history.</p></div></div>
    <form className="customer-form" onSubmit={createSegment}><label>Name<input name="name" maxLength={120} required /></label><label>Inactive for at least (days)<input name="inactiveDays" type="number" min="1" max="3650" /></label><label>Minimum lifetime spend (cents)<input name="minSpend" type="number" min="0" /></label><label>Description<input name="description" maxLength={500} /></label><button className="button-primary" disabled={busy}>{busy ? 'Saving…' : 'Create segment'}</button></form>
    {message && <p className="inline-message" role="status">{message}</p>}{segments.isPending && <section className="table-state">Loading segments…</section>}{segments.isError && <section className="error-panel" role="alert">Couldn’t load segments.</section>}
    {segments.data && segments.data.length === 0 && <section className="empty-panel compact"><h2>No segments yet</h2><p>Start with a rule such as customers inactive for 60 days.</p></section>}
    {segments.data && segments.data.length > 0 && <div className="table-wrap"><table><thead><tr><th>Name</th><th>Rule</th><th>Current members</th><th>Members</th><th>Action</th></tr></thead><tbody>{segments.data.map(segment => <tr key={segment.id}><td><strong>{segment.name}</strong><span className="table-secondary">{segment.description || '—'}</span></td><td>{segment.rule.inactive_days_at_least ? `Inactive ≥ ${segment.rule.inactive_days_at_least} days` : 'Active customers'}{segment.rule.min_total_spend_cents !== undefined ? ` · spend ≥ ${segment.rule.min_total_spend_cents}¢` : ''}</td><td>{segment.member_count}</td><td><button className="text-button" onClick={() => setViewingMembers(segment.id)}>{viewingMembers === segment.id ? 'Refreshing…' : 'View members'}</button></td><td><button className="text-button" onClick={() => void refreshSegment(segment.id)}>Refresh</button></td></tr>)}</tbody></table></div>}
    {viewingMembers && <section className="analytics-section"><div className="section-heading"><h2>Current segment members</h2></div>{members.isPending && <p className="muted">Loading members…</p>}{members.isError && <p className="form-error">Could not load segment members.</p>}{members.data?.map(member => <p className="member-row" key={member.id}><strong>{member.name}</strong><span>{member.email || 'No email'}</span></p>)}{members.data?.length === 0 && <p className="muted">No current members. Refresh the segment after customer activity changes.</p>}</section>}
    <p className="field-help">Refreshing recalculates membership. Entry and exit timestamps are kept so changes can be audited.</p></main>
}

export function CampaignsPage({ organizationId }: { organizationId: string }) {
  const [refreshKey, setRefreshKey] = useState(0)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [analytics, setAnalytics] = useState<CampaignAnalytics | null>(null)
  const [experimentCampaignId, setExperimentCampaignId] = useState<string | null>(null)
  const segments = useQuery({ queryKey: ['segments', organizationId], queryFn: async () => (await api.get<Segment[]>(`/organizations/${organizationId}/segments`)).data, enabled: Boolean(organizationId) })
  const campaigns = useQuery({ queryKey: ['campaigns', organizationId, refreshKey], queryFn: async () => (await api.get<Campaign[]>(`/organizations/${organizationId}/campaigns`)).data, enabled: Boolean(organizationId) })
  async function createCampaign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setMessage(''); const values = new FormData(event.currentTarget); setBusy(true)
    const form = event.currentTarget
    try { await api.post(`/organizations/${organizationId}/campaigns`, { name: String(values.get('name')).trim(), objective: String(values.get('objective')).trim(), segment_id: String(values.get('segmentId')), channel: String(values.get('channel')) }); form.reset(); setRefreshKey(key => key + 1); setMessage('Draft campaign created.') }
    catch { setMessage('Campaign could not be created. Select a segment and enter a unique campaign name.') }
    finally { setBusy(false) }
  }
  async function launch(campaignId: string) {
    setMessage(''); setAnalytics(null)
    try { const result = (await api.post<{ queued: number; eligible: number; excluded: number; delivery_confirmed: boolean }>(`/organizations/${organizationId}/campaigns/${campaignId}/launch`)).data; setMessage(`${result.eligible} eligible recipients queued; ${result.excluded} excluded. Delivery has not been confirmed.`); setRefreshKey(key => key + 1) }
    catch { setMessage('Campaign could not launch. Refresh its segment, check its schedule, and try again.') }
  }
  async function complete(campaignId: string) {
    setMessage('')
    try { await api.post(`/organizations/${organizationId}/campaigns/${campaignId}/complete`); setMessage('Campaign marked complete.'); setRefreshKey(key => key + 1) }
    catch { setMessage('Campaign could not be completed. It must be running first.') }
  }
  async function cancel(campaignId: string) {
    setMessage('')
    try { await api.post(`/organizations/${organizationId}/campaigns/${campaignId}/cancel`); setMessage('Campaign cancelled.'); setRefreshKey(key => key + 1) }
    catch { setMessage('Campaign could not be cancelled.') }
  }
  async function deliver(campaignId: string) {
    setMessage('')
    try { const result = (await api.post<{ attempted: number; accepted_by_smtp: number; suppressed: number; failed: number; retry_scheduled: number }>(`/organizations/${organizationId}/campaigns/${campaignId}/deliver`)).data; setMessage(`${result.accepted_by_smtp} accepted by local SMTP · ${result.suppressed} suppressed · ${result.failed} failed · ${result.retry_scheduled} retries scheduled. Recipient delivery is not confirmed.`); setRefreshKey(key => key + 1) }
    catch { setMessage('Local Mailpit delivery is disabled or the batch could not be processed.') }
  }
  async function viewPerformance(campaignId: string) {
    setMessage(''); setAnalytics(null)
    try { setAnalytics((await api.get<CampaignAnalytics>(`/organizations/${organizationId}/campaigns/${campaignId}/analytics`)).data) }
    catch { setMessage('Campaign analytics could not be loaded.') }
  }
  return <main className="page-content"><div className="page-heading"><div><p className="eyebrow">RETENTION WORK</p><h1>Campaigns</h1><p className="muted">Email campaigns require explicit customer marketing consent. Queueing never confirms delivery.</p></div></div>
    <form className="customer-form" onSubmit={createCampaign}><label>Name<input name="name" maxLength={160} required /></label><label>Objective<input name="objective" maxLength={500} required /></label><label>Audience segment<select name="segmentId" required defaultValue=""><option value="" disabled>Select a segment</option>{segments.data?.map(segment => <option value={segment.id} key={segment.id}>{segment.name} ({segment.member_count})</option>)}</select></label><label>Channel<select name="channel"><option value="manual">Manual follow-up</option><option value="email">Email integration</option><option value="in_app">In-app</option></select></label><button className="button-primary" disabled={busy || !segments.data?.length}>{busy ? 'Saving…' : 'Create campaign'}</button></form>
    {message && <p className="inline-message" role="status">{message}</p>}{campaigns.isPending && <section className="table-state">Loading campaigns…</section>}{campaigns.isError && <section className="error-panel" role="alert">Couldn’t load campaigns.</section>}
    {campaigns.data && campaigns.data.length === 0 && <section className="empty-panel compact"><h2>No campaigns yet</h2><p>Create one after refreshing a segment so it has current members.</p></section>}
    {campaigns.data && campaigns.data.length > 0 && <div className="table-wrap"><table><thead><tr><th>Campaign</th><th>Channel</th><th>Status</th><th>Action</th></tr></thead><tbody>{campaigns.data.map(campaign => <tr key={campaign.id}><td><strong>{campaign.name}</strong><span className="table-secondary">{campaign.objective}</span></td><td>{campaign.channel}</td><td><span className="status-pill">{campaign.status}</span></td><td>{['draft', 'scheduled'].includes(campaign.status) ? <><button className="text-button" onClick={() => void launch(campaign.id)}>Queue recipients</button>{' '}<button className="text-button" onClick={() => void cancel(campaign.id)}>Cancel</button></> : ['running', 'active'].includes(campaign.status) ? <><button className="text-button" onClick={() => void complete(campaign.id)}>Complete</button>{' '}<button className="text-button" onClick={() => void cancel(campaign.id)}>Cancel</button>{campaign.channel === 'email' && campaign.delivery_enabled && <> {' '}<button className="text-button" onClick={() => void deliver(campaign.id)}>Send Mailpit test batch</button></>}</> : <button className="text-button" onClick={() => void viewPerformance(campaign.id)}>View performance</button>}{campaign.channel === 'email' && <> {' '}<button className="text-button" onClick={() => setExperimentCampaignId(campaign.id)}>Experiment</button></>}</td></tr>)}</tbody></table></div>}
    {experimentCampaignId && campaigns.data?.find(campaign => campaign.id === experimentCampaignId) && <CampaignExperimentPanel organizationId={organizationId} campaign={campaigns.data.find(campaign => campaign.id === experimentCampaignId)!} onClose={() => setExperimentCampaignId(null)} />}
    {analytics && <section className="analytics-section" aria-label="Campaign performance"><div className="section-heading"><h2>Campaign performance</h2></div><p>Delivery mode: {analytics.delivery_mode || 'disabled'}</p><p>{analytics.targeted} targeted · {analytics.eligible} eligible · {analytics.excluded} excluded</p><p>{analytics.queued} queued · {analytics.sending} sending · {analytics.accepted} accepted by SMTP · {analytics.delivered} delivered · {analytics.bounced || 0} bounced · {analytics.failed} failed · {analytics.delivery_attempts || 0} attempts</p><p>Offer-attributed net revenue: {analytics.revenue_currency ? formatMoney(analytics.offer_attributed_revenue_cents, analytics.revenue_currency) : '—'} across {analytics.offer_attributed_transaction_count} transaction(s). {analytics.ambiguous_transactions_excluded} ambiguous transaction(s) excluded.</p><p className="field-help">{analytics.attribution_note}</p><p>Incremental revenue: not estimated.</p><p className="field-help">{analytics.incremental_revenue_note}</p>{Object.entries(analytics.suppressed_by_reason).length > 0 && <ul aria-label="Suppression reasons">{Object.entries(analytics.suppressed_by_reason).map(([reason, count]) => <li key={reason}>{reason.replace(/_/g, ' ')}: {count}</li>)}</ul>}</section>}
    <p className="field-help">Queueing does not send email or prove retention impact. Analytics keep queue, delivery, responses, and redemptions distinct.</p></main>
}

export function PredictionsPage({ organizationId }: { organizationId: string }) {
  const [refreshKey, setRefreshKey] = useState(0)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const predictions = useQuery({ queryKey: ['predictions', organizationId, refreshKey], queryFn: async () => (await api.get<Prediction[]>(`/organizations/${organizationId}/predictions`)).data, enabled: Boolean(organizationId) })
  async function run() {
    setBusy(true); setMessage('')
    try { const result = (await api.post<{ count: number; is_calibrated: boolean }>(`/organizations/${organizationId}/predictions/run`, {})).data; setMessage(`${result.count} customers scored. ${result.is_calibrated ? 'Probability calibration was applied; it has not been externally validated.' : 'Probability calibration was not applied.'}`); setRefreshKey(key => key + 1) }
    catch (error: any) { setMessage(error?.response?.data?.error?.message || 'Predictions could not run.') }
    finally { setBusy(false) }
  }
  return <main className="page-content"><div className="page-heading"><div><p className="eyebrow">CHURN MODEL</p><h1>Predictions</h1><p className="muted">Scores are useful for prioritization; they do not prove why a customer may leave.</p></div><button className="button-primary" onClick={() => void run()} disabled={busy}>{busy ? 'Scoring…' : 'Run predictions'}</button></div>
    {message && <p className="inline-message" role="status">{message}</p>}{predictions.isPending && <section className="table-state">Loading latest scores…</section>}{predictions.isError && <section className="error-panel" role="alert">Couldn’t load prediction history.</section>}
    {predictions.data && predictions.data.length === 0 && <section className="empty-panel compact"><h2>No model scores yet</h2><p>Train and register a model using a labeled historical customer dataset, then run a batch here.</p></section>}
    {predictions.data && predictions.data.length > 0 && <div className="table-wrap"><table><thead><tr><th>Customer</th><th>Risk band</th><th>Model score</th><th>Model version</th><th>Predicted at</th><th>Top sensitivities</th></tr></thead><tbody>{predictions.data.map(prediction => <tr key={prediction.id}><td>{prediction.customer_id}</td><td><span className="status-pill">{prediction.risk_band}</span></td><td>{(prediction.probability * 100).toFixed(1)}%</td><td>{prediction.model_version}</td><td>{new Date(prediction.predicted_at).toLocaleString()}</td><td>{prediction.explanation.factors?.map(factor => factor.feature).join(', ') || '—'}</td></tr>)}</tbody></table></div>}
    <p className="field-help">Risk bands use 0.30 and 0.65 default thresholds. Explanations show one-feature-at-a-time score sensitivity, not cause.</p></main>
}

export function OffersPage({ organizationId }: { organizationId: string }) {
  const [refreshKey, setRefreshKey] = useState(0)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [offerId, setOfferId] = useState('')
  const campaigns = useQuery({ queryKey: ['campaigns', organizationId], queryFn: async () => (await api.get<Campaign[]>(`/organizations/${organizationId}/campaigns`)).data, enabled: Boolean(organizationId) })
  const offers = useQuery({ queryKey: ['offers', organizationId, refreshKey], queryFn: async () => (await api.get<Offer[]>(`/organizations/${organizationId}/offers`)).data, enabled: Boolean(organizationId) })
  const settings = useQuery({ queryKey: ['organization-settings', organizationId], queryFn: async () => (await api.get<{ default_currency: string }>(`/organizations/${organizationId}`)).data, enabled: Boolean(organizationId) })
  async function createOffer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget; const values = new FormData(form); setBusy(true); setMessage('')
    try {
      await api.post(`/organizations/${organizationId}/offers`, { campaign_id: values.get('campaignId'), code: values.get('code'), name: values.get('name'), discount_type: values.get('discountType'), discount_value: Number(values.get('discountValue')), currency: settings.data?.default_currency || 'USD', starts_at: new Date(String(values.get('startsAt'))).toISOString(), expires_at: new Date(String(values.get('expiresAt'))).toISOString(), max_redemptions: Number(values.get('maxRedemptions')) || null, max_per_customer: Number(values.get('maxPerCustomer')) || 1, eligibility_rules: { min_transaction_cents: Number(values.get('minSpend')) || undefined } })
      form.reset(); setRefreshKey(key => key + 1); setMessage('Offer created. It can be redeemed only while its campaign is active and the customer is in its audience.')
    } catch { setMessage('Offer could not be created. Check the campaign, dates, percentage range, and organization currency.') }
    finally { setBusy(false) }
  }
  async function validateOrRedeem(event: FormEvent<HTMLFormElement>, redeem: boolean) {
    event.preventDefault(); const values = new FormData(event.currentTarget); setMessage('')
    const endpoint = `/organizations/${organizationId}/offers/${offerId}/${redeem ? 'redeem' : 'validate'}`
    try {
      const result = (await api.post(endpoint, {}, { params: { customer_id: values.get('customerId'), transaction_id: values.get('transactionId') } })).data
      setMessage(redeem ? `Redeemed: ${result.discount_cents} ${result.currency} minor units.` : result.eligible ? `Eligible for ${result.discount_cents} ${offers.data?.find(item => item.id === offerId)?.currency} minor units.` : `Not eligible: ${result.reason}`)
      if (redeem) setRefreshKey(key => key + 1)
    } catch (error: any) { setMessage(error?.response?.data?.error?.message || 'Offer could not be checked.') }
  }
  return <main className="page-content"><div className="page-heading"><div><p className="eyebrow">RETENTION INCENTIVES</p><h1>Offers</h1><p className="muted">Create rule-checked offers and validate eligibility before redemption.</p></div></div>
    <form className="customer-form" onSubmit={createOffer}><label>Campaign<select name="campaignId" required defaultValue=""><option value="" disabled>Select campaign</option>{campaigns.data?.map(campaign => <option value={campaign.id} key={campaign.id}>{campaign.name} · {campaign.status}</option>)}</select></label><label>Code<input name="code" required maxLength={40} /></label><label>Offer name<input name="name" required maxLength={120} /></label><label>Discount type<select name="discountType"><option value="percent">Percent</option><option value="fixed">Fixed minor units</option></select></label><label>Discount value<input name="discountValue" type="number" min="1" required /></label><label>Starts at<input name="startsAt" type="datetime-local" required /></label><label>Expires at<input name="expiresAt" type="datetime-local" required /></label><label>Maximum redemptions<input name="maxRedemptions" type="number" min="1" /></label><label>Per-customer limit<input name="maxPerCustomer" type="number" min="1" defaultValue="1" required /></label><label>Minimum purchase (minor units)<input name="minSpend" type="number" min="1" /></label><button className="button-primary" disabled={busy || !campaigns.data?.length}>{busy ? 'Saving…' : 'Create offer'}</button><p className="field-help">Currency is inherited from the organization: {settings.data?.default_currency || '…'}. Percent values are whole percentages from 1 to 100.</p></form>
    {message && <p className="inline-message" role="status">{message}</p>}{offers.isPending && <section className="table-state">Loading offers…</section>}{offers.isError && <section className="error-panel" role="alert">Couldn’t load offers.</section>}{offers.data && offers.data.length === 0 && <section className="empty-panel compact"><h2>No offers yet</h2><p>Create an offer for a campaign. Redemption eligibility is checked by the backend every time.</p></section>}
    {offers.data && offers.data.length > 0 && <><div className="table-wrap"><table><thead><tr><th>Offer</th><th>Discount</th><th>Campaign</th><th>Valid dates</th><th>Redemption limits</th></tr></thead><tbody>{offers.data.map(offer => <tr key={offer.id}><td><strong>{offer.name}</strong><span className="table-secondary">{offer.code}</span></td><td>{offer.discount_type === 'percent' ? `${offer.discount_value}%` : `${offer.discount_value} ${offer.currency} cents`}</td><td>{campaigns.data?.find(item => item.id === offer.campaign_id)?.name || '—'}</td><td>{new Date(offer.starts_at).toLocaleDateString()} – {new Date(offer.expires_at).toLocaleDateString()}</td><td>{offer.max_redemptions ?? 'No total cap'} · {offer.max_per_customer} per customer</td></tr>)}</tbody></table></div><section className="settings-card"><h2>Check a customer and transaction</h2><form className="settings-form" onSubmit={event => void validateOrRedeem(event, false)}><label>Offer<select value={offerId} onChange={event => setOfferId(event.target.value)} required><option value="" disabled>Select offer</option>{offers.data.map(offer => <option value={offer.id} key={offer.id}>{offer.code} · {offer.name}</option>)}</select></label><label>Customer ID<input name="customerId" required /></label><label>Transaction ID<input name="transactionId" required /></label><button className="button-primary" disabled={!offerId}>Validate</button><button type="button" className="button-secondary" disabled={!offerId} onClick={event => { const form = event.currentTarget.form; if (form) void validateOrRedeem({ preventDefault: () => {}, currentTarget: form } as FormEvent<HTMLFormElement>, true) }}>Redeem</button></form><p className="field-help">The transaction must belong to the customer, be successful, use the offer currency, meet minimum spend, and fit within audience and redemption limits.</p></section></>}
  </main>
}

export function TransactionsPage({ organizationId }: { organizationId: string }) {
  const [refreshKey, setRefreshKey] = useState(0)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const transactions = useQuery({ queryKey: ['transactions', organizationId, refreshKey], queryFn: async () => (await api.get<Transaction[]>(`/organizations/${organizationId}/transactions`, { params: { limit: 100 } })).data, enabled: Boolean(organizationId) })
  const customers = useQuery({ queryKey: ['customers-for-transactions', organizationId], queryFn: async () => (await api.get<{ items: { id: string; name: string }[] }>(`/organizations/${organizationId}/customers`, { params: { limit: 100, status: 'active' } })).data.items, enabled: Boolean(organizationId) })
  const settings = useQuery({ queryKey: ['organization-settings', organizationId], queryFn: async () => (await api.get<{ default_currency: string }>(`/organizations/${organizationId}`)).data, enabled: Boolean(organizationId) })
  async function createTransaction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget; const values = new FormData(form); setBusy(true); setMessage('')
    try { await api.post(`/organizations/${organizationId}/transactions`, { customer_id: values.get('customerId'), amount_cents: Number(values.get('amountCents')), currency: settings.data?.default_currency || 'USD', product_name: String(values.get('productName')).trim() || null, status: values.get('status'), purchase_at: new Date(String(values.get('purchaseAt'))).toISOString() }); form.reset(); setRefreshKey(key => key + 1); setMessage('Transaction recorded.') }
    catch { setMessage('Transaction could not be recorded. Check the customer, positive amount, and organization currency.') }
    finally { setBusy(false) }
  }
  async function refund(transaction: Transaction) {
    try { await api.post(`/organizations/${organizationId}/transactions/${transaction.id}/refunds`, { amount_cents: transaction.amount_cents - transaction.refunded_cents }); setRefreshKey(key => key + 1); setMessage('Remaining refundable amount recorded.') }
    catch { setMessage('Refund failed. Only a successful transaction with a remaining balance can be refunded.') }
  }
  async function settle(transaction: Transaction, status: 'succeeded' | 'failed' | 'cancelled') {
    try { await api.patch(`/organizations/${organizationId}/transactions/${transaction.id}`, { status }); setRefreshKey(key => key + 1); setMessage(`Pending payment marked ${status}.`) }
    catch { setMessage('Only pending transactions can change status.') }
  }
  return <main className="page-content"><div className="page-heading"><div><p className="eyebrow">PURCHASE DATA</p><h1>Transactions</h1><p className="muted">Record purchases and refunds. Failed and cancelled payments never count as revenue.</p></div></div>
    <form className="customer-form" onSubmit={createTransaction}><label>Customer<select name="customerId" defaultValue="" required><option value="" disabled>Select customer</option>{customers.data?.map(customer => <option value={customer.id} key={customer.id}>{customer.name}</option>)}</select></label><label>Amount (minor units)<input name="amountCents" type="number" min="1" required /></label><label>Product<input name="productName" maxLength={160} /></label><label>Payment status<select name="status"><option value="succeeded">Succeeded</option><option value="pending">Pending</option><option value="failed">Failed</option><option value="cancelled">Cancelled</option></select></label><label>Purchase date<input name="purchaseAt" type="datetime-local" required /></label><button className="button-primary" disabled={busy || !customers.data?.length}>{busy ? 'Saving…' : 'Record transaction'}</button><p className="field-help">Currency is inherited from the organization: {settings.data?.default_currency || '…'}. Amounts are entered in minor units (for USD, cents).</p></form>
    {message && <p className="inline-message" role="status">{message}</p>}{transactions.isPending && <section className="table-state">Loading transactions…</section>}{transactions.isError && <section className="error-panel" role="alert">Couldn’t load transactions.</section>}{transactions.data && transactions.data.length === 0 && <section className="empty-panel compact"><h2>No transactions yet</h2><p>Record a successful purchase, a pending payment, or a failed payment.</p></section>}{transactions.data && transactions.data.length > 0 && <div className="table-wrap"><table><thead><tr><th>Purchase date</th><th>Customer</th><th>Product</th><th>Status</th><th>Gross</th><th>Refunded</th><th>Net</th><th>Action</th></tr></thead><tbody>{transactions.data.map(item => <tr key={item.id}><td>{new Date(item.purchase_at).toLocaleDateString()}</td><td>{customers.data?.find(customer => customer.id === item.customer_id)?.name || item.customer_id}</td><td>{item.product_name || '—'}</td><td><span className="status-pill">{item.status}</span></td><td>{formatMoney(item.amount_cents, item.currency)}</td><td>{item.refunded_cents ? formatMoney(item.refunded_cents, item.currency) : '—'}</td><td>{formatMoney(item.net_amount_cents, item.currency)}</td><td>{item.status === 'pending' ? <span><button className="text-button" onClick={() => void settle(item, 'succeeded')}>Settle</button> · <button className="text-button" onClick={() => void settle(item, 'failed')}>Fail</button></span> : ['succeeded', 'partially_refunded'].includes(item.status) && item.refunded_cents < item.amount_cents ? <button className="text-button" onClick={() => void refund(item)}>Refund balance</button> : '—'}</td></tr>)}</tbody></table></div>}
  </main>
}
