import { request } from '@/api/client'

import type { Role } from './guard'

// Staff API types and calls. Every call sends the Supabase access token as a bearer token.

export interface StaffUser {
  id: string
  role: Role
  email: string | null
}

export interface SignIn {
  access_token: string
  expires_in: number
  user: StaffUser
}

export interface AuthConfig {
  demo_mode: boolean
  demo_roles: Role[]
}

export interface Clinic {
  code: string
  name: string
}

export interface Flag {
  event_id: number
  rule_id: string
  level: 'emergency' | 'urgent'
  label: string
  false_alarm: boolean
}

export interface Alert extends Flag {
  session_id: string
  token_no: string | null
  alerted_at: string
}

export interface QueueItem {
  session_id: string
  created_at: string
  status: 'awaiting_confirmation' | 'booked' | 'emergency'
  token_no: string | null
  suggested_target: string | null
  suggested_name: string | null
  confidence: number | null
  final_target: string | null
  final_name: string | null
  decision: 'accepted' | 'overridden' | null
  decided_by: string | null
  override_reason: string | null
  needs_review: boolean
  review_reason: string | null
  slot: { start: string | null; practitioner_name: string | null } | null
  appointment: { id: string; status: string } | null
  flags: Flag[]
}

export interface NoShow {
  appointment_id: string
  slot_start: string
  practitioner_name: string
  target: string
  target_name: string
  patient_name: string
  token_no: string | null
}

export interface QueueResponse {
  date: string
  items: QueueItem[]
  alerts: Alert[]
  no_shows: NoShow[]
  targets: Clinic[]
}

export interface DoctorCard {
  session_id: string
  token_no: string | null
  slot_start: string | null
  practitioner_name: string | null
  clinic: string
  clinic_name: string
  chief_complaint: string | null
  duration: string | null
  answers: { question: string; answer: string }[]
  danger_signs_ticked: string[]
  red_flag_result: string | null
  confirmed_by: string
}

export type ReasonCode =
  | 'wrong_clinic'
  | 'summary_wrong'
  | 'questions_not_useful'
  | 'should_be_urgent'
  | 'other'

export interface NextPatient {
  waiting: number
  patient: DoctorCard | null
  targets: Clinic[]
  reasons: { code: ReasonCode; text: string }[]
}

export interface Feedback {
  thumbs_up: boolean
  reason_code?: ReasonCode
  correct_target?: string
  note?: string
}

export const authApi = {
  config: () => request<AuthConfig>('GET', '/api/auth/config'),
  login: (email: string, password: string) =>
    request<SignIn>('POST', '/api/auth/login', { email, password }),
  demoLogin: (role: Role) => request<SignIn>('POST', '/api/auth/demo-login', { role }),
}

export function staffApi(token: string) {
  const h = { Authorization: `Bearer ${token}` }
  return {
    queue: () => request<QueueResponse>('GET', '/api/staff/queue', undefined, h),
    decide: (sessionId: string, body: { action: 'accept' | 'override'; target?: string; reason?: string }) =>
      request<unknown>('POST', `/api/staff/sessions/${encodeURIComponent(sessionId)}/decision`, body, h),
    falseAlarm: (eventId: number, reason: string) =>
      request<unknown>('POST', `/api/staff/red-flag-events/${eventId}/false-alarm`, { reason }, h),
    undoNoShow: (appointmentId: string, reason: string) =>
      request<unknown>(
        'POST',
        `/api/staff/appointments/${encodeURIComponent(appointmentId)}/undo-no-show`,
        { reason },
        h,
      ),
    nextPatient: () => request<NextPatient>('GET', '/api/doctor/next', undefined, h),
    feedback: (sessionId: string, body: Feedback) =>
      request<unknown>('POST', `/api/doctor/sessions/${encodeURIComponent(sessionId)}/feedback`, body, h),
  }
}

export type StaffApi = ReturnType<typeof staffApi>
