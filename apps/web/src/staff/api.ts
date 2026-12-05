import { request } from '@/api/client'

import type { Role } from './guard'

// Staff API types and calls. Every call sends the Supabase access token as a bearer token.

export interface StaffUser {
  id: string
  role: Role
  email: string | null
  clinic?: string | null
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
  resolved: boolean
}

export interface PatientInfo {
  name: string
  age: number | null
  sex: 'female' | 'male' | 'other' | null
}

export interface Alert extends Flag {
  session_id: string
  token_no: string | null
  patient: PatientInfo | null
  kiosk_location: string | null
  alerted_at: string
  acknowledged_at: string | null
  acknowledged_by: string | null
}

export interface QueueItem {
  session_id: string
  created_at: string
  status: 'awaiting_confirmation' | 'booked' | 'emergency'
  token_no: string | null
  patient: PatientInfo | null
  complaint: string | null
  follow_up: boolean
  suggested_target: string | null
  suggested_name: string | null
  confidence: number | null
  low_confidence: boolean
  final_target: string | null
  final_name: string | null
  decision: 'accepted' | 'overridden' | null
  decided_by: string | null
  override_reason: string | null
  needs_review: boolean
  review_reason: string | null
  review_notes: string[]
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
  patient: PatientInfo | null
  status: 'waiting' | 'called_in'
  called_in_at: string | null
  confidence: number | null
  low_confidence: boolean
  follow_up: boolean
  last_visit: { date: string; clinic: string; clinic_name: string } | null
  feedback_given: boolean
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
  clinic: string
  clinic_name: string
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

// ---- manager console (T12 Part B) ----

export interface TrendPoint {
  date: string
  value: number | null
}

export interface GateResult {
  label: string
  value: number | null
  gate: string
  result: 'passed' | 'failed' | 'waived'
  waiver: string | null
}

export interface GateFromReport extends GateResult {
  report: string
  date: string
  git_sha: string
}

export interface EvalSummary {
  name: string
  date: string
  git_sha: string
  passed: boolean
  gates: GateResult[] | null
}

export interface OverrideRate {
  value: number | null
  decided: number
  simulated: boolean
  trend: TrendPoint[]
}

/** Improving, Stable or Needs attention, from the 7-day trend (null: too few days of data). */
export type TrendStatus = 'improving' | 'stable' | 'attention' | null

/** Which no-show scorer is in use (the real scorer state, app/ml/store.py). */
export interface ScorerStatus {
  method: 'model' | 'rules'
  version: string
  message: string | null
  latest_model: { version: string; passed_gate: boolean; trained_at: string } | null
}

export interface AlertSummary {
  open_now: number
  open_simulated: boolean
  avg_ack_minutes: number | null
  acknowledged: number
  simulated: boolean
}

export interface Kpis {
  days: number
  from: string
  to: string
  wait_minutes: {
    value: number | null
    patients: number
    simulated: boolean
    trend: TrendPoint[]
    status: TrendStatus
    detail: { over: number; of: number; minutes: number }
  }
  consult_minutes: {
    with_kiosk: number | null
    consults: number
    baseline: number | null
    baseline_note: string | null
    simulated: boolean
    trend: TrendPoint[]
    status: TrendStatus
  }
  no_show_rate: {
    value: number | null
    appointments: number
    simulated: boolean
    trend: TrendPoint[]
    status: TrendStatus
    detail: { missed: number; of: number }
  }
  allocation: {
    eval_top1: GateFromReport | null
    override: OverrideRate
    status: TrendStatus
    detail: { moved: number; of: number }
  }
  satisfaction: {
    value: number | null
    ratings: number
    simulated: boolean
    trend: TrendPoint[]
    status: TrendStatus
    detail: { good: number; of: number; score: number }
  }
  alerts: AlertSummary
  noshow_scorer: ScorerStatus
}

/** The one-line verdict on the latest eval run, from the report file and the active waivers. */
export type ExamVerdict =
  | { available: false }
  | {
      available: true
      report: string
      date: string
      passed: boolean
      safety_total: number
      safety_met: number
      safety_failed: string[]
      other_total: number
      other_met: number
      waived: number
      waived_until: string | null
      failed: string[]
    }

export interface Rate {
  value: number | null
  count: number
  of: number
  simulated: boolean
}

export interface AuditChange {
  at: string
  by: string // the raw user id: never shown; use the role, email or seed flag below
  by_email: string | null
  seed: boolean
  role: string
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
}

export interface Governance {
  days: number
  from: string
  to: string
  verdict: ExamVerdict
  noshow_scorer: ScorerStatus
  cost: {
    sessions: number
    p50_inr: number | null
    p95_inr: number | null
    total_inr: number | null
    daily_spend: TrendPoint[]
    fee_inr: number | null
    fee_note: string | null
    p50_share_of_fee: number | null
    simulated: boolean
  }
  quality: { eval_history: EvalSummary[]; override: OverrideRate; cap_hit: Rate; unsure: Rate }
  safety: {
    red_flags_today: {
      date: string
      total: number
      by_level: { emergency: number; urgent: number; unsure: number }
      rules: { rule_id: string; label: string; level: string; count: number; false_alarms: number }[]
      simulated: boolean
    }
    recall_gate: GateFromReport | null
  }
  change: {
    prompt_version: string
    rules_version: string
    bank_version: string
    models: { primary: string; fallback: string; first: string }
    kill_switch: boolean
    last_changes: { kill_switch: AuditChange | null; model_switch: AuditChange | null }
    last_eval: EvalSummary | null
    waivers: { id: string; gate: string; scope: string; owner: string; expires: string }[]
  }
  test_traffic: { window: number; today: number }
}

export interface AdminSettings {
  kill_switch: boolean
  active_model: string
  models: { model: string; role: string }[]
  last_changes: { kill_switch: AuditChange | null; model_switch: AuditChange | null }
}

export interface HighRisk {
  date: string
  booked: number
  unscored: number
  note: string
  high_risk: {
    appointment_id: string
    slot_start: string
    target: string
    target_name: string
    practitioner: string
    patient_name: string
    risk: number
    method: string | null
    reasons: string[]
    reminder_sent: boolean
    suggestion: string
    contacted: { at: string; by: string } | null
  }[]
  contacted: number
  scorer: { method: 'model' | 'rules'; version: string; message: string | null }
}

export interface LearningPanel {
  weeks: number
  override_rate_by_week: { week_start: string; decided: number; overridden: number; override_rate: number }[]
  top_override_reasons: { reason: string; count: number }[]
  queue_pending_total: number
  queue_oldest_days: number | null
  queue_simulated: boolean
  queue_pending_by_reason: { code: string; text: string; count: number }[]
  doctor_thumbs_down_by_reason: { code: string; text: string; count: number }[]
}

export interface QueueCase {
  session_id: string
  created_at: string
  reasons: { code: string; text: string }[]
  suggested_target: string | null
  confidence: number | null
  final_target: string | null
  override_reason: string | null
  status: 'pending' | 'reviewed'
  correct_target: string | null
  note: string | null
  reviewed_by: string | null
  doctor_card: { chief_complaint?: string; duration?: string | null } | null
  priority: 'high' | 'normal' | string
  doctor_reason: string | null
}

export interface ReportText {
  name: string
  markdown: string
  date?: string
  git_sha?: string
  passed?: boolean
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
    acknowledge: (eventId: number) =>
      request<unknown>('POST', `/api/staff/red-flag-events/${eventId}/acknowledge`, undefined, h),
    resolve: (eventId: number) =>
      request<unknown>('POST', `/api/staff/red-flag-events/${eventId}/resolve`, undefined, h),
    undoNoShow: (appointmentId: string, reason: string) =>
      request<unknown>(
        'POST',
        `/api/staff/appointments/${encodeURIComponent(appointmentId)}/undo-no-show`,
        { reason },
        h,
      ),
    nextPatient: () => request<NextPatient>('GET', '/api/doctor/next', undefined, h),
    callIn: (sessionId: string) =>
      request<unknown>('POST', `/api/doctor/sessions/${encodeURIComponent(sessionId)}/call-in`, undefined, h),
    seen: (sessionId: string) =>
      request<unknown>('POST', `/api/doctor/sessions/${encodeURIComponent(sessionId)}/seen`, undefined, h),
    feedback: (sessionId: string, body: Feedback) =>
      request<unknown>('POST', `/api/doctor/sessions/${encodeURIComponent(sessionId)}/feedback`, body, h),
    staffFeedback: (score: number, comment?: string) =>
      request<unknown>('POST', '/api/staff/feedback', comment ? { score, comment } : { score }, h),
    kpis: () => request<Kpis>('GET', '/api/manager/kpis', undefined, h),
    governance: () => request<Governance>('GET', '/api/governance/metrics', undefined, h),
    highRisk: () => request<HighRisk>('GET', '/api/manager/noshow/high-risk', undefined, h),
    contacted: (appointmentId: string, done: boolean) =>
      request<{ appointment_id: string; contacted: { at: string; by: string } | null }>(
        'POST',
        `/api/manager/noshow/${appointmentId}/contacted`,
        { done },
        h,
      ),
    learningPanel: () => request<LearningPanel>('GET', '/api/manager/learning', undefined, h),
    learningQueue: () =>
      request<{ items: QueueCase[]; count: number }>('GET', '/api/learning/queue?status=pending', undefined, h),
    review: (sessionId: string, body: { correct_target: string; note?: string }) =>
      request<unknown>('POST', `/api/learning/queue/${encodeURIComponent(sessionId)}/review`, body, h),
    evalReport: () => request<ReportText>('GET', '/api/governance/reports/eval', undefined, h),
    modelCard: () => request<ReportText>('GET', '/api/governance/reports/model-card', undefined, h),
    adminSettings: () => request<AdminSettings>('GET', '/api/admin/settings', undefined, h),
    killSwitch: (on: boolean, reason: string) =>
      request<AdminSettings>('POST', '/api/admin/kill-switch', { on, reason }, h),
    switchModel: (model: string, reason: string) =>
      request<AdminSettings>('POST', '/api/admin/model', { model, reason }, h),
  }
}

export type StaffApi = ReturnType<typeof staffApi>
