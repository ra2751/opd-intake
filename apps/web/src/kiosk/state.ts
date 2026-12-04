import type { Session } from '@/api/client'
import type {
  BookedStep,
  CheckInResponse,
  FollowUpDetails,
  FollowUpPrompt,
  KioskStep,
  QuestionStep,
  SummaryStep,
} from '@/api/types'

// The kiosk is one screen at a time. All patient data lives only in this state (memory): no
// router, no URL parameters, no browser storage. RESET returns to the welcome screen with nothing.

export type Screen =
  | { name: 'welcome' }
  | { name: 'checkin' }
  | { name: 'followUp'; prompt: FollowUpPrompt }
  | { name: 'followUpConfirm'; details: FollowUpDetails }
  | { name: 'consent' }
  | { name: 'declined' }
  | { name: 'complaint' }
  | { name: 'question'; step: QuestionStep }
  | { name: 'emergency' }
  | { name: 'summary'; step: SummaryStep }
  | { name: 'wrong' }
  | { name: 'booked'; step: BookedStep }
  | { name: 'error'; message: string | null }

export interface KioskState {
  screen: Screen
  session: Session | null
  followUpAnswer: 'yes' | 'no' | null
  /** Bumped on every reset: screens are keyed by it, so their local state is dropped too. */
  visit: number
}

export type Action =
  | { type: 'start' }
  | { type: 'checkedIn'; response: CheckInResponse }
  | { type: 'followUpDetails'; details: FollowUpDetails }
  | { type: 'followUpAnswered'; answer: 'yes' | 'no' }
  | { type: 'consented' }
  | { type: 'declined' }
  | { type: 'step'; step: KioskStep }
  | { type: 'somethingWrong' }
  | { type: 'failed'; message: string | null }
  | { type: 'back' }
  | { type: 'reset' }

export const initialState: KioskState = {
  screen: { name: 'welcome' },
  session: null,
  followUpAnswer: null,
  visit: 0,
}

export function screenForStep(step: KioskStep): Screen {
  switch (step.type) {
    case 'question':
      return { name: 'question', step }
    case 'emergency':
      return { name: 'emergency' }
    case 'summary':
      return { name: 'summary', step }
    case 'booked':
      return { name: 'booked', step }
  }
}

export function reducer(state: KioskState, action: Action): KioskState {
  switch (action.type) {
    case 'start':
      return { ...state, screen: { name: 'checkin' } }
    case 'checkedIn': {
      const { session_id, session_token, follow_up } = action.response
      return {
        ...state,
        session: { id: session_id, token: session_token },
        screen: follow_up ? { name: 'followUp', prompt: follow_up } : { name: 'consent' },
      }
    }
    case 'followUpDetails':
      // "Yes, it's a follow-up": confirm the clinic (and last doctor) before consent.
      return { ...state, screen: { name: 'followUpConfirm', details: action.details } }
    case 'followUpAnswered':
      return { ...state, followUpAnswer: action.answer, screen: { name: 'consent' } }
    case 'consented':
      return { ...state, screen: { name: 'complaint' } }
    case 'declined':
      // Nothing about the patient is kept once consent is declined.
      return { ...initialState, visit: state.visit, screen: { name: 'declined' } }
    case 'step':
      return { ...state, screen: screenForStep(action.step) }
    case 'somethingWrong':
      return { ...initialState, visit: state.visit, screen: { name: 'wrong' } }
    case 'failed':
      return { ...state, screen: { name: 'error', message: action.message } }
    case 'back':
      return state.screen.name === 'checkin' ? { ...state, screen: { name: 'welcome' } } : state
    case 'reset':
      return { ...initialState, visit: state.visit + 1 }
  }
}

/** Screens that hold patient details, so the idle privacy timer runs on them. */
export function holdsPatientData(screen: Screen): boolean {
  return !['welcome', 'emergency'].includes(screen.name)
}
