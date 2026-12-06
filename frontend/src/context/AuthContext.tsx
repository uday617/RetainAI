import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, setAccessToken } from '../services/api'

export type OrganizationMembership = { id: string; name: string; role: 'owner' | 'admin' | 'analyst' | 'viewer' }
export type SignedInUser = { id: string; name: string; email: string; organizations: OrganizationMembership[] }
type AuthPayload = { access_token: string; user: Omit<SignedInUser, 'organizations'>; organizations: OrganizationMembership[] }
type AuthContextValue = {
  user: SignedInUser | null
  loading: boolean
  signIn: (email: string, password: string) => Promise<void>
  signUp: (name: string, email: string, password: string, organizationName: string) => Promise<void>
  signOut: () => Promise<void>
  updateProfile: (name: string) => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<SignedInUser | null>(null)
  const [loading, setLoading] = useState(true)

  const accept = useCallback((payload: AuthPayload) => {
    setAccessToken(payload.access_token)
    setUser({ ...payload.user, organizations: payload.organizations })
  }, [])

  useEffect(() => {
    let alive = true
    async function restoreSession() {
      try {
        const { data: token } = await api.post<{ access_token: string }>('/auth/refresh')
        if (!alive) return
        setAccessToken(token.access_token)
        const { data: profile } = await api.get<SignedInUser>('/auth/me')
        if (alive) setUser(profile)
      } catch {
        if (alive) { setAccessToken(null); setUser(null) }
      } finally {
        if (alive) setLoading(false)
      }
    }
    void restoreSession()
    return () => { alive = false }
  }, [])

  const signIn = useCallback(async (email: string, password: string) => {
    const { data } = await api.post<AuthPayload>('/auth/login', { email, password })
    accept(data)
  }, [accept])

  const signUp = useCallback(async (name: string, email: string, password: string, organizationName: string) => {
    const { data } = await api.post<AuthPayload>('/auth/register', { name, email, password, organization_name: organizationName })
    accept(data)
  }, [accept])

  const signOut = useCallback(async () => {
    try { await api.post('/auth/logout') } finally { setAccessToken(null); setUser(null) }
  }, [])

  const updateProfile = useCallback(async (name: string) => {
    const { data } = await api.patch<Omit<SignedInUser, 'organizations'>>('/auth/me', { name })
    setUser(current => current ? { ...current, ...data } : current)
  }, [])

  const value = useMemo(() => ({ user, loading, signIn, signUp, signOut, updateProfile }), [user, loading, signIn, signUp, signOut, updateProfile])
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const value = useContext(AuthContext)
  if (!value) throw new Error('useAuth must be used inside AuthProvider')
  return value
}
