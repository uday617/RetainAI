import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { type ReactNode } from 'react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  MarketingOptInConfirmationPage,
  MarketingOptInPage,
  MarketingUnsubscribePage,
} from '../pages/CustomerConsentPages'

const mocks = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('../services/api', () => ({ api: { post: mocks.post } }))

function renderPage(page: ReactNode, path = '/') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/marketing-opt-in/:organizationId" element={<MarketingOptInPage />} />
          <Route path="/marketing-confirmation" element={<MarketingOptInConfirmationPage />} />
          <Route path="/unsubscribe" element={<MarketingUnsubscribePage />} />
        </Routes>
        {page}
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('customer marketing consent pages', () => {
  beforeEach(() => {
    mocks.post.mockReset()
    window.history.replaceState(null, '', '/')
  })

  it('requires an explicit opt-in checkbox before requesting confirmation', async () => {
    mocks.post.mockResolvedValue({ data: { status: 'pending' } })
    renderPage(null, '/marketing-opt-in/org-1')
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'customer@example.com' } })
    expect(screen.getByRole('checkbox')).toBeRequired()
    fireEvent.click(screen.getByRole('button', { name: 'Request confirmation' }))
    await waitFor(() => expect(mocks.post).not.toHaveBeenCalled())
    expect(mocks.post).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: 'Request confirmation' }))
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith(
      '/public/organizations/org-1/marketing-opt-in',
      { email: 'customer@example.com', agree_to_marketing: true },
    ))
  })

  it('posts the opt-in token only after a customer confirms', async () => {
    window.history.replaceState(null, '', '/marketing-confirmation#token=confirmation-secret')
    mocks.post.mockResolvedValue({ data: { message: 'Your subscription is confirmed.' } })
    renderPage(<MarketingOptInConfirmationPage />)
    fireEvent.click(screen.getByRole('button', { name: 'Confirm subscription' }))
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith(
      '/public/marketing-opt-in/confirm',
      { token: 'confirmation-secret' },
    ))
    expect(await screen.findByRole('status')).toHaveTextContent('Your subscription is confirmed.')
    expect(window.location.hash).toBe('')
  })

  it('posts unsubscribe confirmation and clears the token from the address bar', async () => {
    window.history.replaceState(null, '', '/unsubscribe#token=unsubscribe-secret')
    mocks.post.mockResolvedValue({ data: { message: 'You are unsubscribed from marketing email.' } })
    renderPage(<MarketingUnsubscribePage />)
    fireEvent.click(screen.getByRole('button', { name: 'Confirm unsubscribe' }))
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith(
      '/public/unsubscribe',
      { token: 'unsubscribe-secret' },
    ))
    expect(await screen.findByRole('status')).toHaveTextContent('You are unsubscribed from marketing email.')
    expect(window.location.hash).toBe('')
  })
})
