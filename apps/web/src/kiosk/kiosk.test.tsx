import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, normalisePhone } from '@/api/client'
import { NONE_OF_THESE, NOT_SURE_SIGN } from '@/api/types'
import { en } from '@/i18n/locales/en'

import { Kiosk } from './Kiosk'
import { formatSlot, toggleSign } from './logic'
import { holdsPatientData, initialState, reducer } from './state'
import { useIdle } from './useIdle'

describe('checklist ticks', () => {
  it('"None of these" clears signs, and a sign clears "None of these"', () => {
    expect(toggleSign(['Chest pain'], NONE_OF_THESE)).toEqual([NONE_OF_THESE])
    expect(toggleSign([NONE_OF_THESE], 'Chest pain')).toEqual(['Chest pain'])
  })
  it('"I am not sure" can go with a real sign (both are sent)', () => {
    expect(toggleSign(['Chest pain'], NOT_SURE_SIGN)).toEqual(['Chest pain', NOT_SURE_SIGN])
    expect(toggleSign(['Chest pain', NOT_SURE_SIGN], NOT_SURE_SIGN)).toEqual(['Chest pain'])
  })
})

describe('phone numbers', () => {
  it.each([
    ['98765 43210', '+919876543210'],
    ['+91 98765-43210', '+919876543210'],
    ['09876543210', '+919876543210'],
    ['12345 67890', null], // not a mobile
    ['98765', null],
  ])('%s -> %s', (raw, expected) => expect(normalisePhone(raw)).toBe(expected))
})

describe('API errors', () => {
  it('maps statuses to kinds the screens understand', () => {
    expect(new ApiError(0, null).kind).toBe('network')
    expect(new ApiError(422, null).kind).toBe('invalid')
    expect(new ApiError(409, 'x').kind).toBe('conflict')
    expect(new ApiError(404, null).kind).toBe('session')
    expect(new ApiError(503, 'Please go to the front desk').kind).toBe('unavailable')
  })
})

describe('kiosk state', () => {
  const checkedIn = reducer(reducer(initialState, { type: 'start' }), {
    type: 'checkedIn',
    response: { session_id: 's1', session_token: 'secret', follow_up: null },
  })

  it('reset drops the session token and every screen detail', () => {
    const after = reducer(checkedIn, { type: 'reset' })
    expect(after.session).toBeNull()
    expect(after.screen).toEqual({ name: 'welcome' })
    expect(after.visit).toBe(checkedIn.visit + 1)
  })

  it('declining consent keeps nothing about the patient', () => {
    const declined = reducer(checkedIn, { type: 'declined' })
    expect(declined.session).toBeNull()
    expect(declined.screen.name).toBe('declined')
  })

  it('a follow-up prompt comes before consent', () => {
    const s = reducer(initialState, {
      type: 'checkedIn',
      response: {
        session_id: 's',
        session_token: 't',
        follow_up: { question: 'Is this a follow-up?', options: ['Yes', 'No'], target: 'ORTHO' },
      },
    })
    expect(s.screen.name).toBe('followUp')
    expect(reducer(s, { type: 'followUpAnswered', answer: 'yes' }).screen.name).toBe('consent')
  })

  it('the privacy timer runs on every screen with patient details', () => {
    expect(holdsPatientData({ name: 'welcome' })).toBe(false)
    expect(holdsPatientData({ name: 'emergency' })).toBe(false) // no patient details shown
    expect(holdsPatientData({ name: 'consent' })).toBe(true)
    expect(holdsPatientData({ name: 'checkin' })).toBe(true)
  })
})

describe('idle privacy reset', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('warns after 60 s, then resets after 20 more', () => {
    const onReset = vi.fn()
    const { result } = renderHook(() => useIdle(true, onReset))
    act(() => vi.advanceTimersByTime(59_000))
    expect(result.current.warning).toBe(false)
    act(() => vi.advanceTimersByTime(1_500))
    expect(result.current.warning).toBe(true)
    act(() => vi.advanceTimersByTime(20_500))
    expect(onReset).toHaveBeenCalledTimes(1)
    expect(result.current.warning).toBe(false)
  })

  it('a touch restarts the quiet period; "I\'m here" keeps the session', () => {
    const onReset = vi.fn()
    const { result } = renderHook(() => useIdle(true, onReset))
    act(() => vi.advanceTimersByTime(50_000))
    act(() => void window.dispatchEvent(new Event('pointerdown')))
    act(() => vi.advanceTimersByTime(50_000))
    expect(result.current.warning).toBe(false)
    act(() => vi.advanceTimersByTime(11_000))
    expect(result.current.warning).toBe(true)
    act(() => result.current.stillHere())
    expect(result.current.warning).toBe(false)
    act(() => vi.advanceTimersByTime(30_000))
    expect(onReset).not.toHaveBeenCalled()
  })

  it('does nothing while paused (welcome screen, or waiting for the API)', () => {
    const onReset = vi.fn()
    renderHook(() => useIdle(false, onReset))
    act(() => vi.advanceTimersByTime(300_000))
    expect(onReset).not.toHaveBeenCalled()
  })
})

describe('slot time', () => {
  it('is shown in the hospital time zone', () => {
    expect(formatSlot('2026-12-04T04:50:00+00:00')).toMatch(/10:20/)
  })
})

describe('kiosk screens', () => {
  const renderKiosk = () =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Kiosk />
      </QueryClientProvider>,
    )

  it('every screen offers "Need help? Ask staff"', () => {
    renderKiosk()
    expect(screen.getByRole('button', { name: en.app.help })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: en.welcome.start }))
    expect(screen.getByRole('heading', { name: en.checkin.title })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: en.app.help })).toBeInTheDocument()
  })

  it('Hindi is listed but not selectable yet', () => {
    renderKiosk()
    expect(screen.getByRole('button', { name: /Hindi/ })).toBeDisabled()
  })

  it('nothing is written to browser storage or the URL', () => {
    const before = window.location.href
    renderKiosk()
    fireEvent.click(screen.getByRole('button', { name: en.welcome.start }))
    fireEvent.change(screen.getByLabelText(en.checkin.phone), { target: { value: '9876543210' } })
    expect(window.localStorage.length).toBe(0)
    expect(window.sessionStorage.length).toBe(0)
    expect(window.location.href).toBe(before)
  })
})
