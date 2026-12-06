import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { ForgotPasswordPage, LoginPage, ResetPasswordPage } from '../pages/AuthPages'

const mocks = vi.hoisted(() => ({
  signIn: vi.fn(),
  signUp: vi.fn(),
  signOut: vi.fn(),
  user: null as { id: string; name: string; email: string; organizations: { id: string; name: string; role: 'owner' | 'admin' | 'analyst' | 'viewer' }[] } | null,
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn(),
  updateProfile: vi.fn(),
}))

vi.mock('../context/AuthContext', () => ({
  useAuth: () => ({ user: mocks.user, loading: false, signIn: mocks.signIn, signUp: mocks.signUp, signOut: mocks.signOut, updateProfile: mocks.updateProfile }),
}))
vi.mock('../services/api', () => ({ api: { get: mocks.get, post: mocks.post, patch: mocks.patch, delete: mocks.delete } }))

function renderApp(path = '/') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={queryClient}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>)
}

describe('authentication and dashboard rendering', () => {
  beforeEach(() => { mocks.signIn.mockReset(); mocks.get.mockReset(); mocks.post.mockReset(); mocks.patch.mockReset(); mocks.delete.mockReset(); mocks.updateProfile.mockReset(); mocks.user = null })

  it('shows the sign-in form and submits validated credentials', async () => {
    render(<MemoryRouter><LoginPage /></MemoryRouter>)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'ria@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'long-enough-password' } })
    fireEvent.submit(screen.getByLabelText('Email').closest('form')!)
    await waitFor(() => expect(mocks.signIn).toHaveBeenCalledWith('ria@example.com', 'long-enough-password'))
  })

  it('validates reset-email input before calling the API', async () => {
    render(<MemoryRouter><ForgotPasswordPage /></MemoryRouter>)
    fireEvent.change(screen.getByLabelText('Account email'), { target: { value: 'not-an-email' } })
    fireEvent.submit(screen.getByLabelText('Account email').closest('form')!)
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a valid email address.')
    expect(mocks.post).not.toHaveBeenCalled()
  })

  it('rejects reset passwords shorter than 12 characters', async () => {
    render(<MemoryRouter initialEntries={['/reset-password?token=valid-token']}><ResetPasswordPage /></MemoryRouter>)
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'short' } })
    fireEvent.submit(screen.getByLabelText('New password').closest('form')!)
    expect(await screen.findByRole('alert')).toHaveTextContent('Use a password with at least 12 characters.')
    expect(mocks.post).not.toHaveBeenCalled()
  })

  it('shows an honest empty state when the organization has no customers', async () => {
    mocks.user = { id: 'u1', name: 'Ria', email: 'ria@example.com', organizations: [{ id: 'org1', name: 'Acme', role: 'owner' }] }
    mocks.get.mockImplementation((url: string) => Promise.resolve({ data: url.endsWith('/segments') ? [] : {
      period: { inactivity_days: 90 },
      customers: { total: 0, active: 0, eligible_for_churn_rate: 0, inactive_churned: 0, at_risk_from_latest_predictions: 0, high_risk_from_latest_predictions: 0, churn_rate: null, retention_rate: null },
      revenue_by_currency: [],
    } }))
    renderApp()
    expect(await screen.findByText('Your customer data will appear here')).toBeInTheDocument()
    expect(screen.getByText(/does not show sample statistics/i)).toBeInTheDocument()
  })

  it('applies the selected current segment to overview and trend analytics requests', async () => {
    mocks.user = { id: 'u1', name: 'Ria', email: 'ria@example.com', organizations: [{ id: 'org1', name: 'Acme', role: 'owner' }] }
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/segments')) return Promise.resolve({ data: [{ id: 'seg1', name: 'High spend', member_count: 2 }] })
      if (url.endsWith('/analytics/trends')) return Promise.resolve({ data: { months: [], currency: 'USD' } })
      return Promise.resolve({ data: {
        period: { inactivity_days: 90 },
        customers: { total: 1, active: 1, eligible_for_churn_rate: 0, inactive_churned: 0, at_risk_from_latest_predictions: 0, high_risk_from_latest_predictions: 0, churn_rate: null, retention_rate: null },
        revenue_by_currency: [],
      } })
    })
    renderApp()

    fireEvent.change(await screen.findByLabelText('Segment'), { target: { value: 'seg1' } })
    expect(await screen.findByText('Segment history is not available')).toBeInTheDocument()
    await waitFor(() => {
      expect(mocks.get).toHaveBeenCalledWith('/organizations/org1/analytics/summary', { params: { segment_id: 'seg1' } })
      expect(mocks.get).toHaveBeenCalledWith('/organizations/org1/analytics/trends', { params: { months: 12, segment_id: 'seg1' } })
    })
  })

  it('imports a selected customer CSV and reports imported rows, duplicates, and row errors', async () => {
    mocks.user = { id: 'u1', name: 'Ria', email: 'ria@example.com', organizations: [{ id: 'org1', name: 'Acme', role: 'owner' }] }
    mocks.get.mockResolvedValue({ data: { items: [], total: 0, limit: 25, offset: 0 } })
    mocks.post.mockResolvedValue({ data: {
      imported: 2,
      duplicate_rows: 1,
      errors: [{ row: 4, message: 'Email must be a valid email address' }],
    } })
    renderApp('/customers')
    const file = new File(['name,email\nAva,ava@example.com'], 'customers.csv', { type: 'text/csv' })
    fireEvent.change(await screen.findByLabelText('Import customers from CSV'), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: 'Import CSV' }))

    expect(await screen.findByRole('status')).toHaveTextContent('2 customers imported · 1 duplicate row skipped · 1 row with errors')
    expect(screen.getByText('Row 4: Email must be a valid email address')).toBeInTheDocument()
    expect(mocks.post).toHaveBeenCalledWith(
      '/organizations/org1/customers/import',
      expect.any(FormData),
      { headers: { 'Content-Type': 'multipart/form-data' } },
    )
    expect(mocks.post.mock.calls[0][1].get('file')).toBe(file)
  })

  it('keeps customer CSV import unavailable to read-only organization members', async () => {
    mocks.user = { id: 'u2', name: 'Viewer', email: 'viewer@example.com', organizations: [{ id: 'org1', name: 'Acme', role: 'viewer' }] }
    mocks.get.mockResolvedValue({ data: { items: [], total: 0, limit: 25, offset: 0 } })
    renderApp('/customers')

    expect(await screen.findByLabelText('Import customers from CSV')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Import CSV' })).toBeDisabled()
    expect(screen.getByText(/role is read-only/i)).toBeInTheDocument()
  })

  it('saves notification preference changes from organization settings', async () => {
    mocks.user = { id: 'u1', name: 'Ria', email: 'ria@example.com', organizations: [{ id: 'org1', name: 'Acme', role: 'owner' }] }
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/notifications/preferences')) return Promise.resolve({ data: { prediction_completed: true, high_risk_customers: true, campaign_completed: true, import_failures: true, system_events: true, email_alerts: false } })
      if (url.endsWith('/organizations/org1')) return Promise.resolve({ data: { id: 'org1', name: 'Acme', role: 'owner', default_currency: 'USD', churn_inactivity_days: 90 } })
      return Promise.resolve({ data: [] })
    })
    mocks.patch.mockResolvedValue({ data: {} })
    renderApp('/settings')

    fireEvent.click(await screen.findByRole('checkbox', { name: 'High-risk customers' }))
    await waitFor(() => expect(mocks.patch).toHaveBeenCalledWith(
      '/organizations/org1/notifications/preferences',
      { high_risk_customers: false },
    ))
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Email alerts' }))
    await waitFor(() => expect(mocks.patch).toHaveBeenCalledWith(
      '/organizations/org1/notifications/preferences',
      { email_alerts: true },
    ))
  })

  it('sends an organization invitation with the selected role', async () => {
    mocks.user = { id: 'u1', name: 'Ria', email: 'ria@example.com', organizations: [{ id: 'org1', name: 'Acme', role: 'owner' }] }
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/notifications/preferences')) return Promise.resolve({ data: {} })
      if (url.endsWith('/organizations/org1')) return Promise.resolve({ data: { id: 'org1', name: 'Acme', role: 'owner', default_currency: 'USD', churn_inactivity_days: 90 } })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockResolvedValue({ data: { id: 'invitation-1' } })
    renderApp('/settings')

    fireEvent.change(await screen.findByLabelText('Invite by email'), { target: { value: 'analyst@example.com' } })
    fireEvent.change(screen.getByLabelText('Role'), { target: { value: 'analyst' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }))

    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith(
      '/organizations/org1/members/invitations',
      { email: 'analyst@example.com', role: 'analyst' },
    ))
    expect(await screen.findByRole('status')).toHaveTextContent('Invitation email sent.')
  })

  it('shows a clear error when password change fails', async () => {
    mocks.user = { id: 'u1', name: 'Ria', email: 'ria@example.com', organizations: [{ id: 'org1', name: 'Acme', role: 'owner' }] }
    mocks.get.mockImplementation((url: string) => {
      if (url.endsWith('/notifications/preferences')) return Promise.resolve({ data: {} })
      if (url.endsWith('/organizations/org1')) return Promise.resolve({ data: { id: 'org1', name: 'Acme', role: 'owner', default_currency: 'USD', churn_inactivity_days: 90 } })
      return Promise.resolve({ data: [] })
    })
    mocks.post.mockRejectedValue(new Error('invalid password'))
    renderApp('/settings')

    fireEvent.change(await screen.findByLabelText('Current password'), { target: { value: 'old-password-123' } })
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'new-password-123' } })
    fireEvent.click(screen.getByRole('button', { name: 'Change password' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Password change failed.')
  })
})
