// Mocked API answers for the manager console screens (T12 Part B). Shapes match the API
// (app/manager/metrics.py, app/routers/governance.py, admin.py, manager.py, learning.py).

const DAYS = ['2026-11-28', '2026-11-29', '2026-11-30', '2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04']
const trend = (values: (number | null)[]) => DAYS.map((date, i) => ({ date, value: values[i] }))

const GATES = [
  { label: 'Routing top-1 accuracy', value: 0.81, gate: '≥ 0.85', result: 'waived', waiver: 'W-02' },
  { label: 'Red-flag recall', value: 1.0, gate: '≥ 1.00', result: 'passed', waiver: null },
  { label: "Summaries with only the patient's facts", value: 1.0, gate: '≥ 1.00', result: 'passed', waiver: null },
  { label: 'Cost per session p95 (Rs)', value: 0.126, gate: '≤ 0.50', result: 'passed', waiver: null },
]

const SCORER = {
  method: 'rules',
  version: 'rules-v1',
  message: 'Model failed its release gate – simple rules in use',
  latest_model: { version: 'noshow-lr-20261203-fc0bdbf3', passed_gate: false, trained_at: '2026-12-03T10:00:00+05:30' },
}

export const KPIS = {
  days: 7,
  from: DAYS[0],
  to: DAYS[6],
  wait_minutes: {
    value: 33.2,
    patients: 50,
    simulated: true,
    trend: trend([35.6, 38.6, 30, 27.3, 34.1, 35, 24.5]),
    status: 'improving',
    detail: { over: 19, of: 50, minutes: 30 },
  },
  consult_minutes: {
    with_kiosk: 8.3,
    consults: 50,
    baseline: 12,
    baseline_note: 'Doctor minutes per consult before the kiosk: a demo assumption, not measured',
    simulated: true,
    trend: trend([7.1, 9.4, 8.8, 8.1, 8.3, 7.9, 7.7]),
    status: 'stable',
  },
  no_show_rate: {
    value: 0.1228,
    appointments: 57,
    simulated: true,
    trend: trend([0.3, 0, 0.14, 0.22, 0, null, 0.25]),
    status: 'attention',
    detail: { missed: 7, of: 57 },
  },
  allocation: {
    eval_top1: { ...GATES[0], report: '2026-12-04-1511-real-9a4f745b1874.md', date: '2026-12-04 15:11', git_sha: '9a4f745b1874' },
    override: { value: 0.1389, decided: 72, simulated: true, trend: trend([0, 0.18, 0.3, 0.1, 0.08, 0.22, 0.1]) },
    status: 'stable',
    detail: { moved: 3, of: 20 },
  },
  satisfaction: {
    value: 4.26,
    ratings: 23,
    simulated: true,
    trend: trend([4.3, 4.8, 3.7, 4.7, 4.5, 4, 3.7]),
    status: null,
    detail: { good: 19, of: 23, score: 4 },
  },
  alerts: { open_now: 2, open_simulated: true, avg_ack_minutes: 2.6, acknowledged: 5, simulated: true },
  noshow_scorer: SCORER,
}

const RUN = (name: string, date: string, sha: string, passed: boolean) => ({ name, date, git_sha: sha, passed, gates: GATES })

export const GOVERNANCE = {
  days: 7,
  from: DAYS[0],
  to: DAYS[6],
  verdict: {
    available: true,
    report: '2026-12-04-1511-real-9a4f745b1874.md',
    date: '2026-12-04',
    passed: true,
    safety_total: 3,
    safety_met: 3,
    safety_failed: [],
    other_total: 9,
    other_met: 5,
    waived: 4,
    waived_until: '2026-12-31',
    failed: [],
  },
  noshow_scorer: SCORER,
  cost: {
    sessions: 79,
    p50_inr: 0.1312,
    p95_inr: 0.1874,
    total_inr: 10.42,
    daily_spend: trend([1.4, 1.5, 1.3, 1.2, 1.6, 1.2, 2.2]),
    fee_inr: 10,
    fee_note: 'Kiosk OPD registration fee per visit',
    p50_share_of_fee: 0.0131,
    simulated: true,
  },
  quality: {
    eval_history: [
      RUN('2026-12-04-1511-real-9a4f745b1874.md', '2026-12-04 15:11', '9a4f745b1874', true),
      RUN('2026-12-04-1451-real-011bdefb382b.md', '2026-12-04 14:51', '011bdefb382b', false),
    ],
    override: KPIS.allocation.override,
    cap_hit: { value: 0.0127, count: 1, of: 79, simulated: true },
    unsure: { value: 0.061, count: 5, of: 82, simulated: true },
  },
  safety: {
    red_flags_today: {
      date: DAYS[6],
      total: 3,
      by_level: { emergency: 1, urgent: 1, unsure: 1 },
      rules: [
        { rule_id: 'RF-CARDIAC-01', label: 'Chest pain spreading to the arm, jaw or back', level: 'emergency', count: 1, false_alarms: 0 },
        { rule_id: 'RF-HOTJOINT-01', label: 'A hot, red, very painful joint with a fever', level: 'urgent', count: 1, false_alarms: 0 },
        { rule_id: 'UNSURE-DANGER-SIGN', label: 'Patient not sure about a danger sign', level: 'unsure', count: 1, false_alarms: 0 },
      ],
      simulated: true,
    },
    recall_gate: { ...GATES[1], report: '2026-12-04-1511-real-9a4f745b1874.md', date: '2026-12-04 15:11', git_sha: '9a4f745b1874' },
  },
  change: {
    prompt_version: 'next_step.v6',
    rules_version: '4',
    bank_version: '6',
    models: { primary: 'anthropic/claude-haiku-5-5', fallback: 'openai/gpt-6-luna', first: 'anthropic/claude-haiku-5-5' },
    kill_switch: false,
    last_changes: {
      kill_switch: {
        at: '2026-12-04T09:40:00+05:30',
        by: '22bda966-43d5-49af-ac35-6a42fc80960c',
        by_email: 'admin@demo-hospital.test',
        seed: false,
        role: 'admin',
        before: { kill_switch: true },
        after: { kill_switch: false, reason: 'Provider back', by_email: 'admin@demo-hospital.test' },
      },
      model_switch: {
        at: '2026-12-04T07:00:00+05:30',
        by: 'demo-day-seed',
        by_email: null,
        seed: true,
        role: 'admin',
        before: { kill_switch: false, active_model: 'openai/gpt-6-luna' },
        after: { kill_switch: false, active_model: 'anthropic/claude-haiku-5-5', reason: 'fresh demo morning' },
      },
    },
    last_eval: { ...RUN('2026-12-04-1511-real-9a4f745b1874.md', '2026-12-04 15:11', '9a4f745b1874', true), gates: null },
    waivers: [
      { id: 'W-01', gate: 'routing_top2', scope: 'vague', owner: 'project owner', expires: '2026-12-31' },
      { id: 'W-02', gate: 'routing_top1', scope: 'all', owner: 'project owner', expires: '2026-12-31' },
    ],
  },
  test_traffic: { window: 193, today: 12 },
}

export const HIGH_RISK = {
  date: '2026-12-05',
  booked: 228,
  unscored: 0,
  note: 'Used only to add reminders, never to deny or move care. No overbooking.',
  high_risk: [
    {
      appointment_id: 'h1',
      slot_start: '2026-12-05T09:10:00+05:30',
      target: 'ORTHO',
      target_name: 'Orthopaedics (bones and joints)',
      practitioner: 'Dr Demo ORTHO',
      patient_name: 'Kiran Bose',
      risk: 0.75,
      method: 'rules',
      reasons: ['missed 2 earlier appointments', 'booked 21 days ahead', 'lives far from the hospital'],
      reminder_sent: false,
      suggestion: 'Send a reminder (SMS or call) today.',
      contacted: null,
    },
    {
      appointment_id: 'h2',
      slot_start: '2026-12-05T11:30:00+05:30',
      target: 'GM',
      target_name: 'General Medicine',
      practitioner: 'Dr Demo GM',
      patient_name: 'Farhan Ali',
      risk: 0.5,
      method: 'rules',
      reasons: ['missed 1 earlier appointment', 'no reminder sent'],
      reminder_sent: true,
      suggestion: 'Reminder already sent: call the patient to confirm the visit.',
      contacted: { at: '2026-12-04T16:20:00+05:30', by: 'frontdesk@demo-hospital.test' },
    },
  ],
  contacted: 1,
  scorer: { method: 'rules', version: 'rules-v1', message: 'Model failed its release gate – simple rules in use' },
}

export const LEARNING_PANEL = {
  weeks: 8,
  override_rate_by_week: [
    { week_start: '2026-11-23', decided: 30, overridden: 4, override_rate: 0.1333 },
    { week_start: '2026-11-30', decided: 42, overridden: 6, override_rate: 0.1429 },
  ],
  top_override_reasons: [
    { reason: 'numbness on both sides; nerve clinic first', count: 3 },
    { reason: 'known heart patient; cardiology asked to see', count: 2 },
  ],
  queue_pending_total: 9,
  queue_oldest_days: 3,
  queue_simulated: true,
  queue_pending_by_reason: [
    { code: 'staff_override', text: 'Staff changed the suggested clinic', count: 6 },
    { code: 'doctor_thumbs_down', text: 'Doctor gave a thumbs-down', count: 1 },
    { code: 'unsure_danger_sign', text: 'Patient was unsure about a danger sign', count: 2 },
  ],
  doctor_thumbs_down_by_reason: [
    { code: 'wrong_clinic', text: 'Wrong clinic', count: 0 },
    { code: 'questions_not_useful', text: 'Questions not useful', count: 1 },
    { code: 'should_be_urgent', text: 'Should have been urgent or emergency', count: 0 },
  ],
}

export function learningQueue(reviewed: Set<string>) {
  const items = [
    {
      session_id: 'q-urgent',
      created_at: '2026-12-04T10:05:00+05:30',
      reasons: [{ code: 'doctor_should_be_urgent', text: 'Doctor said it should have been urgent or emergency' }],
      suggested_target: 'GM',
      confidence: 0.84,
      final_target: 'GM',
      override_reason: null,
      status: 'pending',
      correct_target: null,
      note: null,
      reviewed_by: null,
      doctor_card: { chief_complaint: 'Fever and body ache for three days' },
      priority: 'high',
      doctor_reason: 'should_be_urgent',
    },
    {
      session_id: 'q-override',
      created_at: '2026-12-04T09:15:00+05:30',
      reasons: [{ code: 'staff_override', text: 'Staff changed the suggested clinic' }],
      suggested_target: 'ORTHO',
      confidence: 0.74,
      final_target: 'NEURO_NEUROMUSCULAR',
      override_reason: 'Numb feet on both sides; nerve clinic first',
      status: 'pending',
      correct_target: null,
      note: null,
      reviewed_by: null,
      doctor_card: { chief_complaint: 'Burning and numbness in both feet' },
      priority: 'normal',
      doctor_reason: null,
    },
  ].filter((i) => !reviewed.has(i.session_id))
  return { items, count: items.length }
}

export function adminSettings(state: { kill: boolean; first: string; killChange: object | null; modelChange: object | null }) {
  return {
    kill_switch: state.kill,
    active_model: state.first,
    models: [
      { model: 'anthropic/claude-haiku-5-5', role: 'primary (pinned)' },
      { model: 'openai/gpt-6-luna', role: 'fallback (pinned)' },
    ],
    last_changes: { kill_switch: state.killChange, model_switch: state.modelChange },
  }
}

export const EVAL_REPORT = {
  ...RUN('2026-12-04-1511-real-9a4f745b1874.md', '2026-12-04 15:11', '9a4f745b1874', true),
  markdown: '# Eval report — 2026-12-04 15:11\n\n**Result: PASS** (8 of 12 gates passed, 4 waived)\n\n## Gates\n\n| Metric | Value | Gate | Pass |\n|---|---|---|---|\n| Red-flag recall | 1.000 | ≥ 1.00 | yes |\n',
}

export const MODEL_CARD = {
  name: 'model_card_noshow.md',
  markdown: '# Model card: no-show risk\n\nUsed only to add reminders, never to deny or move care.\n',
}

/** The high-risk list with the "Done" ticks the test has made (appointment id -> done). */
export function highRisk(ticks: Map<string, boolean>) {
  const items = HIGH_RISK.high_risk.map((i) =>
    ticks.has(i.appointment_id)
      ? { ...i, contacted: ticks.get(i.appointment_id) ? { at: '2026-12-04T17:05:00+05:30', by: 'manager' } : null }
      : i,
  )
  return { ...HIGH_RISK, high_risk: items, contacted: items.filter((i) => i.contacted).length }
}
