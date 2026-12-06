import axios, { type InternalAxiosRequestConfig } from 'axios'

const baseURL = import.meta.env.VITE_API_BASE_URL || '/api/v1'
let accessToken: string | null = null
let refreshInFlight: Promise<string | null> | null = null

export function setAccessToken(token: string | null) {
  accessToken = token
}

export const api = axios.create({ baseURL, withCredentials: true, headers: { 'Content-Type': 'application/json' } })

api.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  if (accessToken) config.headers.Authorization = `Bearer ${accessToken}`
  return config
})

api.interceptors.response.use((response) => response, async (error: unknown) => {
  if (!axios.isAxiosError(error)) throw error
  const request = error.config as (InternalAxiosRequestConfig & { _retried?: boolean }) | undefined
  if (error.response?.status !== 401 || !request || request._retried || request.url?.includes('/auth/refresh')) throw error
  request._retried = true
  refreshInFlight ??= axios.post<{ access_token: string }>(`${baseURL}/auth/refresh`, {}, { withCredentials: true })
    .then(({ data }) => data.access_token)
    .catch(() => null)
    .finally(() => { refreshInFlight = null })
  const token = await refreshInFlight
  if (!token) throw error
  setAccessToken(token)
  request.headers.Authorization = `Bearer ${token}`
  return api(request)
})
