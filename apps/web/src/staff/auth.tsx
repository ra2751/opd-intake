import { useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'

import { ApiError } from '@/api/client'

import { staffApi, type SignIn, type StaffApi, type StaffUser } from './api'

// The staff sign-in lives in memory only: no cookies, no browser storage. Closing or reloading
// the tab signs the person out, and the token is dropped when it expires.

interface AuthValue {
  user: StaffUser | null
  api: StaffApi | null
  notice: 'expired' | null
  signIn: (result: SignIn) => void
  signOut: (reason?: 'expired') => void
  /** Wraps a staff call: a 401 (expired or revoked sign-in) signs the person out. */
  guard: <T>(call: () => Promise<T>) => Promise<T>
}

const AuthContext = createContext<AuthValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [session, setSession] = useState<{ token: string; user: StaffUser; expiresAt: number } | null>(
    null,
  )
  const [notice, setNotice] = useState<'expired' | null>(null)

  const signOut = useCallback(
    (reason?: 'expired') => {
      setSession(null)
      setNotice(reason ?? null)
      queryClient.clear()
    },
    [queryClient],
  )

  const signIn = useCallback((result: SignIn) => {
    setNotice(null)
    setSession({
      token: result.access_token,
      user: result.user,
      expiresAt: Date.now() + result.expires_in * 1000,
    })
  }, [])

  useEffect(() => {
    if (!session) return
    const timer = window.setTimeout(() => signOut('expired'), Math.max(0, session.expiresAt - Date.now()))
    return () => window.clearTimeout(timer)
  }, [session, signOut])

  const api = useMemo(() => (session ? staffApi(session.token) : null), [session])

  const guard = useCallback(
    async <T,>(call: () => Promise<T>): Promise<T> => {
      try {
        return await call()
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) signOut('expired')
        throw e
      }
    },
    [signOut],
  )

  const value = useMemo(
    () => ({ user: session?.user ?? null, api, notice, signIn, signOut, guard }),
    [session, api, notice, signIn, signOut, guard],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthValue {
  const value = useContext(AuthContext)
  if (!value) throw new Error('useAuth needs <AuthProvider>')
  return value
}
