import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { en } from '@/i18n/locales/en'
import { Complaint } from '@/kiosk/screens/Complaint'
import { initialState, reducer } from '@/kiosk/state'

import type { SignIn } from './api'
import { AuthProvider, useAuth } from './auth'
import { StatusWord } from './board'
import { canOpen, homeFor, MENUS, pageAt, pagesFor, type Role } from './guard'
import { navigate } from './router'
import { StaffApp } from './StaffApp'

describe('route guard', () => {
  it('each role opens only its own pages', () => {
    expect(canOpen('doctor', 'doctor')).toBe(true)
    expect(canOpen('doctor', 'desk')).toBe(false)
    expect(canOpen('front_desk', 'doctor')).toBe(false)
    expect(canOpen('front_desk', 'desk')).toBe(true)
    expect(canOpen('front_desk', 'dashboard')).toBe(false)
    expect(canOpen('doctor', 'governance')).toBe(false)
    expect(canOpen('manager', 'settings')).toBe(false) // kill switch and model switch: admin only
    expect(canOpen('admin', 'settings')).toBe(true)
    expect(canOpen('manager', 'evalReport')).toBe(true)
    expect(canOpen('front_desk', 'modelCard')).toBe(false)
    expect(pageAt('/staff/manager')).toBeNull()
  })

  it('each role sees only its pages in the menu, in order (Section 4)', () => {
    const managerMenu = ['dashboard', 'governance', 'noshow', 'learning', 'desk']
    expect(pagesFor('manager')).toEqual(managerMenu)
    expect(pagesFor('admin')).toEqual([...managerMenu, 'settings'])
    expect(pagesFor('front_desk')).toEqual(['desk', 'noshow'])
    expect(canOpen('front_desk', 'noshow')).toBe(true) // the desk makes the reminder calls
    expect(pagesFor('doctor')).toEqual(['doctor'])
    for (const [role, pages] of Object.entries(MENUS) as [Role, string[]][])
      expect(pagesFor(role)).toEqual(pages) // nothing in a menu that the role cannot open
  })

  it('manager and admin land on the dashboard; front desk and doctor on their own page', () => {
    expect(homeFor('manager')).toBe('dashboard')
    expect(homeFor('admin')).toBe('dashboard')
    expect(homeFor('front_desk')).toBe('desk')
    expect(homeFor('doctor')).toBe('doctor')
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

  it.each([
    ['manager', '/staff/dashboard', ['Dashboard', 'AI Governance', 'No-show list', 'Learning', 'Front desk']],
    ['admin', '/staff/dashboard', ['Dashboard', 'AI Governance', 'No-show list', 'Learning', 'Front desk', 'Settings']],
    ['front_desk', '/staff/desk', ['Front desk', 'No-show list']],
    ['doctor', '/staff/doctor', ['Doctor']],
  ] as const)('%s lands on %s after sign-in with only its menu', async (role, path, menu) => {
    act(() => navigate('/staff/login', true))
    renderStaff(role)
    const nav = await screen.findByRole('navigation', { name: en.staff.nav })
    await vi.waitFor(() => expect(window.location.pathname).toBe(path))
    expect(Array.from(nav.querySelectorAll('a')).map((a) => a.textContent)).toEqual(menu)
  })

  it('a manager who opens Settings is told it is not for their role', async () => {
    act(() => navigate('/staff/settings', true))
    renderStaff('manager')
    expect(await screen.findByRole('heading', { name: en.staff.noAccess.title })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Go to Dashboard' })).toBeInTheDocument()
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

describe('KPI status word (T12 step 2c)', () => {
  it.each([
    ['improving', en.board.status.improving],
    ['stable', en.board.status.stable],
    ['attention', en.board.status.attention],
  ] as const)('%s is shown as a word with an icon, never colour alone', (status, word) => {
    const { container } = render(<StatusWord status={status} />)
    expect(screen.getByText(word)).toBeTruthy()
    expect(container.querySelector('svg[aria-hidden]')).not.toBeNull()
    expect(container.textContent).toContain(en.board.statusHelp) // how it is worked out, for screen readers
  })

  it('says when there are too few days for a trend', () => {
    render(<StatusWord status={null} />)
    expect(screen.getByText(en.board.status.none)).toBeTruthy()
  })
})
