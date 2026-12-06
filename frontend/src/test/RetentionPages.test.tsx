import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { type ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { CampaignsPage, OffersPage, PredictionsPage, SegmentsPage, TransactionsPage } from '../pages/RetentionPages'

const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() }))
vi.mock('../services/api', () => ({ api: { get: mocks.get, post: mocks.post, patch: mocks.patch, delete: mocks.delete } }))

function renderPage(page: ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={queryClient}>{page}</QueryClientProvider>)
}

describe('retention workflow pages', () => {
  beforeEach(() => { mocks.get.mockReset(); mocks.post.mockReset(); mocks.patch.mockReset(); mocks.delete.mockReset() })
  it('creates an inactive-customer segment with validated rule fields', async () => {
    mocks.get.mockResolvedValue({ data: [] })
    mocks.post.mockResolvedValue({ data: { id: 'segment-1' } })
    renderPage(<SegmentsPage organizationId="org-1" />)
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Quiet customers' } })
    fireEvent.change(screen.getByLabelText('Inactive for at least (days)'), { target: { value: '60' } })
    fireEvent.submit(screen.getByLabelText('Name').closest('form')!)
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/segments', expect.objectContaining({ name: 'Quiet customers', rule: { status: 'active', inactive_days_at_least: 60, min_total_spend_cents: undefined } })))
  })

  it('requires a refreshed segment audience before creating a campaign', async () => {
    mocks.get.mockImplementation((url: string) => url.endsWith('/segments') ? Promise.resolve({ data: [{ id: 'seg-1', name: 'At risk', member_count: 2 }] }) : Promise.resolve({ data: [] }))
    mocks.post.mockResolvedValue({ data: { id: 'campaign-1' } })
    renderPage(<CampaignsPage organizationId="org-1" />)
    expect(await screen.findByRole('option', { name: 'At risk (2)' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Win back' } })
    fireEvent.change(screen.getByLabelText('Objective'), { target: { value: 'Encourage a repeat purchase' } })
    fireEvent.change(screen.getByLabelText('Audience segment'), { target: { value: 'seg-1' } })
    fireEvent.submit(screen.getByLabelText('Name').closest('form')!)
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/campaigns', expect.objectContaining({ name: 'Win back', segment_id: 'seg-1' })))
  }, 15000)

  it('completes a running campaign and refreshes the campaign list', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/segments')) return Promise.resolve({ data: [] })
      if (url.endsWith('/campaigns')) return Promise.resolve({ data: [{ id: 'campaign-1', name: 'Win back', objective: 'Repeat purchase', channel: 'manual', status: 'running' }] })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockResolvedValue({ data: { id: 'campaign-1', status: 'completed' } })
    renderPage(<CampaignsPage organizationId="org-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Complete' }))
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/campaigns/campaign-1/complete'))
    expect(await screen.findByRole('status')).toHaveTextContent('Campaign marked complete.')
  })

  it('shows eligible and excluded campaign analytics with suppression reasons', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/campaigns')) return Promise.resolve({ data: [{ id: 'campaign-1', name: 'Win back', objective: 'Repeat purchase', channel: 'email', status: 'completed' }] })
      if (url.endsWith('/analytics')) return Promise.resolve({ data: { targeted: 4, eligible: 2, excluded: 2, suppressed_by_reason: { unsubscribed: 1, missing_email: 1 }, queued: 1, sending: 0, accepted: 1, delivered: 0, bounced: 1, failed: 0, delivery_mode: 'mailpit', delivery_attempts: 2, offer_attributed_revenue_cents: 0, offer_attributed_transaction_count: 0, ambiguous_transactions_excluded: 0, attribution_note: 'Only explicitly linked offers are counted.', incremental_revenue_cents: null, incremental_revenue_note: 'No randomized holdout.', revenue_currency: 'USD' } })
      return Promise.resolve({ data: [] })
    })
    renderPage(<CampaignsPage organizationId="org-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'View performance' }))

    expect(await screen.findByRole('region', { name: 'Campaign performance' })).toHaveTextContent('4 targeted · 2 eligible · 2 excluded')
    expect(screen.getByRole('region', { name: 'Campaign performance' })).toHaveTextContent('1 bounced')
    expect(screen.getByRole('region', { name: 'Campaign performance' })).toHaveTextContent('Offer-attributed net revenue: $0.00 across 0 transaction(s).')
    expect(screen.getByRole('region', { name: 'Campaign performance' })).toHaveTextContent('Incremental revenue: not estimated.')
    expect(screen.getByRole('list', { name: 'Suppression reasons' })).toHaveTextContent('unsubscribed: 1')
    expect(mocks.get).toHaveBeenCalledWith('/organizations/org-1/campaigns/campaign-1/analytics')
  })

  it('configures an email holdout before campaign launch', async () => {
    let configured = false
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/campaigns')) return Promise.resolve({ data: [{ id: 'campaign-1', name: 'Win back', objective: 'Repeat purchase', channel: 'email', status: 'draft' }] })
      if (url.endsWith('/segments')) return Promise.resolve({ data: [] })
      if (url.endsWith('/experiment')) return configured ? Promise.resolve({ data: { id: 'experiment-1', campaign_id: 'campaign-1', control_percentage: 20, outcome_window_days: 45, transaction_data_complete_through: null, transaction_data_source: null } }) : Promise.reject({ response: { status: 404 } })
      if (url.endsWith('/experiment/report')) return Promise.resolve({ data: { outcome_data_available: false, outcome_unavailable_reason: 'Complete the campaign before reporting experiment outcomes.', treatment: { assigned: 0, retained: null, retention_rate: null, net_revenue_cents: null, average_net_revenue_cents: null }, control: { assigned: 0, retained: null, retention_rate: null, net_revenue_cents: null, average_net_revenue_cents: null }, retention_sample_size_plan: { assumed_control_retention_rate: null, minimum_detectable_effect_percentage_points: 10, significance_alpha: 0.05, target_power: 0.8, recommended_treatment: null, recommended_control: null, current_treatment: 0, current_control: 0, status: 'assumption_required', note: 'Planning.' }, retention_statistics: null, incremental_revenue_cents: null, incremental_revenue_note: 'Pending.', revenue_currency: null, revenue_lift_unavailable_reason: null } })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockImplementation((url: string, body: unknown) => {
      if (url.endsWith('/experiment')) configured = true
      return Promise.resolve({ data: { id: 'experiment-1', ...(body as object) } })
    })
    renderPage(<CampaignsPage organizationId="org-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Experiment' }))
    expect(await screen.findByText(/No experiment is configured/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Control group (%)'), { target: { value: '20' } })
    fireEvent.change(screen.getByLabelText('Outcome window (days)'), { target: { value: '45' } })
    fireEvent.click(screen.getByRole('button', { name: 'Configure experiment' }))
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/campaigns/campaign-1/experiment', { control_percentage: 20, outcome_window_days: 45 }))
    expect(await screen.findByText(/20% control · 80% treatment · 45-day fixed outcome window/)).toBeInTheDocument()
  })

  it('shows assignments, cautious retention statistics, sample planning and separate revenue views', async () => {
    const experiment = { id: 'experiment-1', campaign_id: 'campaign-1', control_percentage: 20, outcome_window_days: 30, transaction_data_complete_through: '2026-12-01T00:00:00Z', transaction_data_source: 'verified ledger' }
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/campaigns')) return Promise.resolve({ data: [{ id: 'campaign-1', name: 'Win back', objective: 'Repeat purchase', channel: 'email', status: 'completed' }] })
      if (url.endsWith('/segments')) return Promise.resolve({ data: [] })
      if (url.endsWith('/experiment')) return Promise.resolve({ data: experiment })
      if (url.endsWith('/experiment/assignments')) return Promise.resolve({ data: [{ id: 'assignment-1', customer_id: 'customer-1', variant: 'control', assignment_bucket: 2, assigned_at: '2026-10-01T00:00:00Z' }] })
      if (url.endsWith('/experiment/report')) return Promise.resolve({ data: {
        outcome_data_available: true, outcome_unavailable_reason: null, revenue_currency: 'USD', revenue_lift_unavailable_reason: null,
        treatment: { assigned: 80, retained: 50, retention_rate: 0.625, net_revenue_cents: 10000, average_net_revenue_cents: 125 },
        control: { assigned: 20, retained: 8, retention_rate: 0.4, net_revenue_cents: 2000, average_net_revenue_cents: 100 },
        incremental_retention_lift_percentage_points: 22.5, incremental_revenue_cents: 2000, incremental_revenue_note: 'Intention-to-treat estimate.',
        retention_statistics: { method: 'Newcombe-Wilson', confidence_level: 0.95, difference_percentage_points: 22.5, confidence_interval_lower_percentage_points: 2.4, confidence_interval_upper_percentage_points: 40.1, significance_alpha: 0.05, p_value: 0.03, significance_status: 'significant', minimum_expected_cell_count: 11.6, note: 'Approximate interval; not proof of causality.' },
        retention_sample_size_plan: { assumed_control_retention_rate: null, minimum_detectable_effect_percentage_points: 10, significance_alpha: 0.05, target_power: 0.8, recommended_treatment: null, recommended_control: null, current_treatment: 80, current_control: 20, status: 'assumption_required', note: 'Approximate planning target.' },
      } })
      if (url.endsWith('/analytics')) return Promise.resolve({ data: { offer_attributed_revenue_cents: 700, offer_attributed_transaction_count: 2, revenue_currency: 'USD', attribution_note: 'Explicitly linked offer redemptions only.' } })
      return Promise.resolve({ data: [] })
    })
    renderPage(<CampaignsPage organizationId="org-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Experiment' }))
    const results = await screen.findByRole('region', { name: 'Experiment results' })
    expect(screen.getByText('customer-1')).toBeInTheDocument()
    expect(results).toHaveTextContent('Observed retention difference: 22.50 percentage points (95% CI 2.40 to 40.10).')
    expect(results).toHaveTextContent('Statistically significant at α=0.05 (two-sided p=0.0300). This does not by itself establish causality.')
    expect(results).toHaveTextContent('Offer-attributed net revenue: $7.00 across 2 explicitly linked transaction(s).')
    expect(results).toHaveTextContent('Experiment incremental revenue: $20.00.')
    expect(results).toHaveTextContent('Enter a baseline retention assumption')
    fireEvent.change(screen.getByLabelText('Assumed control retention (%)'), { target: { value: '40' } })
    await waitFor(() => expect(mocks.get).toHaveBeenCalledWith('/organizations/org-1/campaigns/campaign-1/experiment/report', { params: { assumed_control_retention_rate: 0.4, minimum_detectable_effect_percentage_points: 10 } }))
  })

  it('keeps incomplete experiment outcomes pending rather than showing zero', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/campaigns')) return Promise.resolve({ data: [{ id: 'campaign-1', name: 'Win back', objective: 'Repeat purchase', channel: 'email', status: 'running' }] })
      if (url.endsWith('/segments')) return Promise.resolve({ data: [] })
      if (url.endsWith('/experiment')) return Promise.resolve({ data: { id: 'experiment-1', campaign_id: 'campaign-1', control_percentage: 10, outcome_window_days: 30, transaction_data_complete_through: null, transaction_data_source: null } })
      if (url.endsWith('/experiment/assignments')) return Promise.resolve({ data: [] })
      if (url.endsWith('/experiment/report')) return Promise.resolve({ data: {
        outcome_data_available: false, outcome_unavailable_reason: 'Complete the campaign before reporting experiment outcomes.', revenue_currency: null, revenue_lift_unavailable_reason: null,
        treatment: { assigned: 0, retained: null, retention_rate: null, net_revenue_cents: null, average_net_revenue_cents: null },
        control: { assigned: 0, retained: null, retention_rate: null, net_revenue_cents: null, average_net_revenue_cents: null },
        incremental_retention_lift_percentage_points: null, incremental_revenue_cents: null, incremental_revenue_note: 'Pending.', retention_statistics: null,
        retention_sample_size_plan: { assumed_control_retention_rate: null, minimum_detectable_effect_percentage_points: 10, significance_alpha: 0.05, target_power: 0.8, recommended_treatment: null, recommended_control: null, current_treatment: 0, current_control: 0, status: 'assumption_required', note: 'Approximate planning target.' },
      } })
      if (url.endsWith('/analytics')) return Promise.resolve({ data: { offer_attributed_revenue_cents: 0, offer_attributed_transaction_count: 0, revenue_currency: 'USD', attribution_note: 'Attribution note.' } })
      return Promise.resolve({ data: [] })
    })
    renderPage(<CampaignsPage organizationId="org-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Experiment' }))
    const results = await screen.findByRole('region', { name: 'Experiment results' })
    expect(results).toHaveTextContent('Results pending: Complete the campaign before reporting experiment outcomes. Retention and revenue outcomes are null, not zero.')
    expect(results).not.toHaveTextContent('Treatment retention: 0/0')
  })

  it('only shows and dispatches a Mailpit batch when the backend enables it', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/campaigns')) return Promise.resolve({ data: [{ id: 'campaign-1', name: 'Win back', objective: 'Repeat purchase', channel: 'email', status: 'active', delivery_enabled: true }] })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockResolvedValue({ data: { attempted: 1, accepted_by_smtp: 1, suppressed: 0, failed: 0, retry_scheduled: 0 } })
    renderPage(<CampaignsPage organizationId="org-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Send Mailpit test batch' }))

    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/campaigns/campaign-1/deliver'))
    expect(await screen.findByRole('status')).toHaveTextContent('1 accepted by local SMTP')
    expect(screen.getByRole('status')).toHaveTextContent('Recipient delivery is not confirmed.')
  })

  it('records a transaction using the selected customer and organization currency', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/customers')) return Promise.resolve({ data: { items: [{ id: 'customer-1', name: 'Ava' }] } })
      if (url.endsWith('/organizations/org-1')) return Promise.resolve({ data: { default_currency: 'USD' } })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockResolvedValue({ data: { id: 'transaction-1' } })
    renderPage(<TransactionsPage organizationId="org-1" />)
    await screen.findByRole('option', { name: 'Ava' })
    const customerSelect = await screen.findByRole('combobox', { name: 'Customer' })
    fireEvent.change(customerSelect, { target: { value: 'customer-1' } })
    expect((customerSelect as HTMLSelectElement).value).toBe('customer-1')
    fireEvent.change(screen.getByLabelText('Amount (minor units)'), { target: { value: '2500' } })
    fireEvent.change(screen.getByLabelText('Product'), { target: { value: 'Annual plan' } })
    fireEvent.change(screen.getByLabelText('Purchase date'), { target: { value: '2026-12-05T10:00' } })
    fireEvent.submit(screen.getByLabelText('Customer').closest('form')!)

    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/transactions', expect.objectContaining({
      customer_id: 'customer-1',
      amount_cents: 2500,
      currency: 'USD',
      product_name: 'Annual plan',
      status: 'succeeded',
      purchase_at: expect.any(String),
    })))
    expect(await screen.findByRole('status')).toHaveTextContent('Transaction recorded.')
  })

  it('reports model calibration status after running predictions', async () => {
    mocks.get.mockResolvedValue({ data: [] })
    mocks.post.mockResolvedValue({ data: { count: 3, is_calibrated: false } })
    renderPage(<PredictionsPage organizationId="org-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Run predictions' }))

    expect(await screen.findByRole('status')).toHaveTextContent('3 customers scored. Probability calibration was not applied.')
    expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/predictions/run', {})
  })

  it('does not imply that applied calibration was externally validated', async () => {
    mocks.get.mockResolvedValue({ data: [] })
    mocks.post.mockResolvedValue({ data: { count: 3, is_calibrated: true } })
    renderPage(<PredictionsPage organizationId="org-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Run predictions' }))

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Probability calibration was applied; it has not been externally validated.',
    )
  })

  it('creates an offer using the organization currency and selected campaign', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/campaigns')) return Promise.resolve({ data: [{ id: 'campaign-1', name: 'Win back', status: 'active' }] })
      if (url.endsWith('/organizations/org-1')) return Promise.resolve({ data: { default_currency: 'USD' } })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockResolvedValue({ data: { id: 'offer-1' } })
    renderPage(<OffersPage organizationId="org-1" />)
    await screen.findByRole('option', { name: /Win back.*active/ })
    const campaignSelect = await screen.findByRole('combobox', { name: 'Campaign' })
    fireEvent.change(campaignSelect, { target: { value: 'campaign-1' } })
    expect((campaignSelect as HTMLSelectElement).value).toBe('campaign-1')
    fireEvent.change(screen.getByLabelText('Code'), { target: { value: 'SAVE10' } })
    fireEvent.change(screen.getByLabelText('Offer name'), { target: { value: 'Ten percent off' } })
    fireEvent.change(screen.getByLabelText('Discount value'), { target: { value: '10' } })
    fireEvent.change(screen.getByLabelText('Starts at'), { target: { value: '2026-12-01T10:00' } })
    fireEvent.change(screen.getByLabelText('Expires at'), { target: { value: '2026-12-31T10:00' } })
    fireEvent.submit(screen.getByLabelText('Campaign').closest('form')!)

    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/offers', expect.objectContaining({
      campaign_id: 'campaign-1',
      code: 'SAVE10',
      discount_type: 'percent',
      discount_value: 10,
      currency: 'USD',
    })))
    expect(await screen.findByRole('status')).toHaveTextContent('Offer created.')
  })

  it('redeems an eligible offer for a customer and transaction', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/campaigns')) return Promise.resolve({ data: [{ id: 'campaign-1', name: 'Win back', status: 'active' }] })
      if (url.endsWith('/offers')) return Promise.resolve({ data: [{ id: 'offer-1', campaign_id: 'campaign-1', code: 'SAVE10', name: 'Ten percent off', discount_type: 'percent', discount_value: 10, currency: 'USD', starts_at: '2026-12-01T10:00:00Z', expires_at: '2026-12-31T10:00:00Z', max_redemptions: 1, max_per_customer: 1 }] })
      if (url.endsWith('/organizations/org-1')) return Promise.resolve({ data: { default_currency: 'USD' } })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockResolvedValue({ data: { eligible: true, discount_cents: 500, currency: 'USD' } })
    renderPage(<OffersPage organizationId="org-1" />)

    fireEvent.change(await screen.findByRole('combobox', { name: 'Offer' }), { target: { value: 'offer-1' } })
    fireEvent.change(screen.getByLabelText('Customer ID'), { target: { value: 'customer-1' } })
    fireEvent.change(screen.getByLabelText('Transaction ID'), { target: { value: 'transaction-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Redeem' }))

    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith(
      '/organizations/org-1/offers/offer-1/redeem',
      {},
      { params: { customer_id: 'customer-1', transaction_id: 'transaction-1' } },
    ))
    expect(await screen.findByRole('status')).toHaveTextContent('Redeemed: 500 USD minor units.')
  })

  it('refunds the remaining balance of a successful transaction', async () => {
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/customers')) return Promise.resolve({ data: { items: [{ id: 'customer-1', name: 'Ava' }] } })
      if (url.endsWith('/transactions')) return Promise.resolve({ data: [{ id: 'transaction-1', customer_id: 'customer-1', amount_cents: 2500, refunded_cents: 500, net_amount_cents: 2000, currency: 'USD', status: 'partially_refunded', product_name: 'Annual plan', purchase_at: '2026-12-05T10:00:00Z' }] })
      if (url.endsWith('/organizations/org-1')) return Promise.resolve({ data: { default_currency: 'USD' } })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockResolvedValue({ data: { id: 'refund-1' } })
    renderPage(<TransactionsPage organizationId="org-1" />)

    fireEvent.click(await screen.findByRole('button', { name: 'Refund balance' }))
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith(
      '/organizations/org-1/transactions/transaction-1/refunds',
      { amount_cents: 2000 },
    ))
    expect(await screen.findByRole('status')).toHaveTextContent('Remaining refundable amount recorded.')
  })
})
