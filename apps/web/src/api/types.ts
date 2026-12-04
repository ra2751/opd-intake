// Kiosk API shapes, mirroring services/api/app/agent/schemas.py (CLAUDE.md §6).

export type BodyArea = 'head' | 'chest' | 'abdomen' | 'back' | 'arm' | 'leg' | 'general'
export const BODY_AREAS: readonly BodyArea[] = [
  'head',
  'chest',
  'abdomen',
  'back',
  'arm',
  'leg',
  'general',
]
export const MAX_TEXT_CHARS = 500
export const NONE_OF_THESE = 'None of these'
export const NOT_SURE_SIGN = 'I am not sure about one of these'

export interface CheckInExisting {
  kind: 'existing'
  phone: string
  otp: string
}

export interface CheckInNew {
  kind: 'new'
  phone: string
  name: string
  age: number
  sex: 'female' | 'male' | 'other'
}

export type CheckInRequest = CheckInExisting | CheckInNew

export interface FollowUpPrompt {
  question: string
  options: string[]
  target: string
}

/** The visit being followed up, for the kiosk's confirm step (T12). */
export interface FollowUpDetails {
  target: string
  target_name: string
  practitioner_name: string | null
  last_visit: string | null
}

export interface CheckInResponse {
  session_id: string
  session_token: string
  follow_up: FollowUpPrompt | null
}

export interface ConsentRequest {
  accepted: boolean
  follow_up_answer?: 'yes' | 'no' | null
}

export interface ConsentResponse {
  status: 'consented' | 'declined'
  message: string | null
  body_areas: string[]
}

export interface ComplaintRequest {
  body_area: BodyArea
  text: string
}

export interface AnswerRequest {
  question_id: string
  answer?: string
  selected?: string[]
}

export interface QuestionStep {
  type: 'question'
  question_id: string
  text: string
  options: string[] | null
  multi_select: boolean
  kind: 'danger_screen' | 'bank' | 'free_text' | 'fixed'
  number: number
  max_questions: number
}

export interface EmergencyStep {
  type: 'emergency'
  message: string
}

export interface SummaryStep {
  type: 'summary'
  patient_summary: string
  routed_target: string
  routed_target_name: string
  needs_review: boolean
}

export interface SlotOut {
  id: string
  start: string
  practitioner_name: string
}

export interface BookedStep {
  type: 'booked'
  token_no: string
  routed_target: string
  routed_target_name: string
  slot: SlotOut | null
  qr_payload: string
  message: string
}

export type KioskStep = QuestionStep | EmergencyStep | SummaryStep | BookedStep
