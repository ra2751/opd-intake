import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { en } from '@/i18n/locales/en'
import { Complaint } from '@/kiosk/screens/Complaint'
import { initialState, reducer } from '@/kiosk/state'

import type { SignIn } from './api'
import { AuthProvider, useAuth } from './auth'
import { canOpen, homeFor, pageAt, pagesFor, type Role } from './guard'
import { navigate } from './router'
import { StaffApp } from './StaffApp'

describe('route guard', () => {
  it('each role opens only its own pages', () => {
    expect(canOpen('doctor', 'doctor')).toBe(true)
    expect(canOpen('doctor', 'desk')).toBe(false)
    expect(canOpen('front_desk', 'doctor')).toBe(false)
    expect(canOpen('front_desk', 'desk')).toBe(true)
    expect(pagesFor('manager')).toEqual(['desk']) // manager pages come in Part B
    expect(pagesFor('admin')).toEqual(['desk'])
    expect(homeFor('doctor')).toBe('doctor')
    expect(homeFor('front_desk')).toBe('desk')
    expect(pageAt('/staff/manager')).toBeNull()
  })
})

function signInAs(role: Role): SignIn {
  return { access_token: `token-${role}`, expires_in: 3600, user: { id: role, role, email: `${role}@x.test` } }
}

function SignedIn({ role }: { role: Role }) {
  const { signIn, user } = useAuth()
  useEffect(() => {
    if (!user) signIn(signInAs(role))
  }, [role, signIn, user])
  return user ? <StaffApp /> : null
}

function renderStaff(role: Role | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <AuthProvider>{role ? <SignedIn role={role} /> : <StaffApp />}</AuthProvider>
    </QueryClientProvider>,
  )
}

describe('staff pages in the browser', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ demo_mode: false, demo_roles: [] }))),
    )
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    act(() => navigate('/', true))
  })

  it('a doctor who opens the front-desk page is told it is not for their role', async () => {
    act(() => navigate('/staff/desk', true))
    renderStaff('doctor')
    expect(await screen.findByRole('heading', { name: en.staff.noAccess.title })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: en.desk.title })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Go to Doctor' })).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: en.staff.nav })
    expect(nav).toHaveTextContent('Doctor')
    expect(nav).not.toHaveTextContent('Front desk')
  })

  it('signed out, every staff page shows the sign-in page', async () => {
    act(() => navigate('/staff/doctor', true))
    renderStaff(null)
    expect(await screen.findByRole('heading', { name: en.login.title })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/staff/login')
    expect(screen.queryByText(en.login.demoTitle)).not.toBeInTheDocument() // demo mode is off
  })

  it('the sign-in token is kept in memory only', async () => {
    act(() => navigate('/staff/doctor', true))
    renderStaff('doctor')
    await screen.findByRole('heading', { name: en.doctor.title })
    expect(window.localStorage.length).toBe(0)
    expect(window.sessionStorage.length).toBe(0)
    expect(document.cookie).toBe('')
  })
})

describe('kiosk follow-up (T12)', () => {
  it('"Yes, a follow-up" shows the confirm step before consent', () => {
    const details = { target: 'ORTHO', target_name: 'Orthopaedics', practitioner_name: 'Dr A', last_visit: null }
    const s = reducer(initialState, { type: 'followUpDetails', details })
    expect(s.screen).toEqual({ name: 'followUpConfirm', details })
    const confirmed = reducer(s, { type: 'followUpAnswered', answer: 'yes' })
    expect(confirmed.followUpAnswer).toBe('yes')
    expect(confirmed.screen.name).toBe('consent')
    expect(reducer(s, { type: 'followUpAnswered', answer: 'no' }).followUpAnswer).toBe('no')
  })

  it('asks "Anything new since your last visit?" with a one-tap "No"', () => {
    const onSubmit = vi.fn()
    render(<Complaint followUp error={null} onSubmit={onSubmit} />)
    expect(screen.getByRole('heading', { name: en.complaint.followUpTitle })).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument() // no body-area grid
    fireEvent.click(screen.getByRole('button', { name: en.complaint.justFollowUp }))
    expect(onSubmit).toHaveBeenCalledWith({ body_area: 'general', text: en.complaint.justFollowUpText })
  })

  it('typed news goes to the API like any complaint (checked by the red-flag rules there)', () => {
    const onSubmit = vi.fn()
    render(<Complaint followUp error={null} onSubmit={onSubmit} />)
    fireEvent.change(screen.getByLabelText(en.complaint.orTell), { target: { value: 'Now my chest hurts' } })
    fireEvent.click(screen.getByRole('button', { name: en.app.continue }))
    expect(onSubmit).toHaveBeenCalledWith({ body_area: 'general', text: 'Now my chest hurts' })
  })
})
