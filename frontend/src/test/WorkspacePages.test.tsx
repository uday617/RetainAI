import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { type ReactNode } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AssistantPage, NotificationsPage } from '../pages/WorkspacePages'

const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), patch: vi.fn() }))
vi.mock('../services/api', () => ({ api: { get: mocks.get, post: mocks.post, patch: mocks.patch } }))

function renderPage(page: ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={queryClient}><MemoryRouter>{page}</MemoryRouter></QueryClientProvider>)
}

describe('workspace pages', () => {
  beforeEach(() => { mocks.get.mockReset(); mocks.post.mockReset(); mocks.patch.mockReset() })

  it('sends an assistant question and displays the persisted answer', async () => {
    mocks.post.mockResolvedValue({ data: { conversation_id: 'conversation-1' } })
    mocks.get.mockResolvedValue({ data: { messages: [
      { id: 'message-1', role: 'user', content: 'What is our churn rate?' },
      { id: 'message-2', role: 'assistant', content: 'The current churn rate is 20%.' },
    ] } })
    renderPage(<AssistantPage organizationId="org-1" />)
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'What is our churn rate?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))

    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/organizations/org-1/ai/chat', {
      message: 'What is our churn rate?',
      conversation_id: null,
    }))
    expect(await screen.findByText('The current churn rate is 20%.')).toBeInTheDocument()
  })

  it('marks an organization notification as read', async () => {
    mocks.get.mockResolvedValue({ data: [
      { id: 'notification-1', notification_type: 'high_risk_customers', title: 'Review high-risk customers', body: 'Three customers are high risk.', read_at: null, created_at: '2026-12-05T10:00:00Z' },
    ] })
    mocks.patch.mockResolvedValue({ data: { id: 'notification-1', read_at: '2026-12-05T10:01:00Z' } })
    renderPage(<NotificationsPage organizationId="org-1" />)

    expect(await screen.findByText('Review high-risk customers')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Mark read' }))
    await waitFor(() => expect(mocks.patch).toHaveBeenCalledWith('/organizations/org-1/notifications/notification-1/read'))
  })
})
