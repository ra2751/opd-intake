import { useTranslation } from 'react-i18next'

import { CircleCheck, TriangleAlert } from 'lucide-react'

import type { AuditChange, EvalSummary, ExamVerdict, GateFromReport } from './api'
import { LoadState, PageLink, ReportLinks, Section, SimulatedBadge, StatCard } from './board'
import { pct, rupees, useBoard, useWho } from './boardData'
import { dateTimeIST, dayMonth } from './format'
import { Badge, PageTitle } from './ui'

/** The AI Governance tab (T12 Part B, Section 5.2): cost, quality, safety, change and
 * accountability, and the separate test-traffic count. Read-only: the kill switch and the
 * model switch are on the admin's Settings page. */
export function Governance() {
  const { t } = useTranslation()
  const gov = useBoard('governance', (api) => api.governance())
  const g = gov.data
  if (!g) {
    return (
      <>
        <PageTitle>{t('governance.title')}</PageTitle>
        <LoadState error={gov.isError} />
      </>
    )
  }
  const fee = g.cost.fee_inr === null ? '' : rupees(g.cost.fee_inr)
  return (
    <>
      <PageTitle sub={t('board.window', { days: g.days, from: g.from, to: g.to })}>{t('governance.title')}</PageTitle>
      <Verdict verdict={g.verdict} />

      <Section title={t('governance.cost')} aside={<SimulatedBadge show={g.cost.simulated} />}>
        <div className="grid gap-4 md:grid-cols-3">
          <StatCard
            title={t('governance.p50')}
            value={g.cost.p50_inr === null ? null : rupees(g.cost.p50_inr)}
            help={t('governance.sessions', { count: g.cost.sessions })}
          />
          <StatCard title={t('governance.p95')} value={g.cost.p95_inr === null ? null : rupees(g.cost.p95_inr)} />
          <StatCard
            title={t('governance.dailySpend')}
            value={g.cost.total_inr === null ? null : rupees(g.cost.total_inr)}
            trend={g.cost.daily_spend}
            format={rupees}
          />
        </div>
        <p className="mt-3 text-body">
          <span className="font-semibold">{t('governance.fee', { fee })}: </span>
          {g.cost.p50_share_of_fee === null
            ? t('board.noData')
            : t('governance.feeShare', { share: pct(g.cost.p50_share_of_fee) })}
          {g.cost.fee_note ? <span className="text-ink-muted"> ({g.cost.fee_note})</span> : null}
        </p>
      </Section>

      <Section title={t('governance.quality')}>
        <div className="mb-4 grid gap-4 md:grid-cols-3">
          <StatCard
            title={t('governance.override')}
            value={g.quality.override.value === null ? null : pct(g.quality.override.value)}
            help={t('board.of', {
              count: Math.round((g.quality.override.value ?? 0) * g.quality.override.decided),
              total: g.quality.override.decided,
            })}
            simulated={g.quality.override.simulated}
            trend={g.quality.override.trend}
            format={pct}
          />
          <StatCard
            title={t('governance.capHit')}
            value={g.quality.cap_hit.value === null ? null : pct(g.quality.cap_hit.value)}
            help={t('board.of', {
              count: g.quality.cap_hit.count,
              total: g.quality.cap_hit.of,
            })}
            simulated={g.quality.cap_hit.simulated}
          />
          <StatCard
            title={t('governance.unsure')}
            value={g.quality.unsure.value === null ? null : pct(g.quality.unsure.value)}
            help={t('board.of', {
              count: g.quality.unsure.count,
              total: g.quality.unsure.of,
            })}
            simulated={g.quality.unsure.simulated}
          />
        </div>
        <EvalHistory runs={g.quality.eval_history} />
      </Section>

      <Section title={t('governance.safety')} aside={<SimulatedBadge show={g.safety.red_flags_today.simulated} />}>
        <div className="grid gap-4 md:grid-cols-2">
          <article className="rounded-kiosk border-2 border-line bg-surface p-4">
            <h3 className="mb-2 text-body font-semibold">{t('governance.redFlagsToday')}</h3>
            <p className="mb-2 text-title font-bold">{g.safety.red_flags_today.total}</p>
            <p className="mb-2 flex flex-wrap gap-2">
              {(['emergency', 'urgent', 'unsure'] as const).map((level) => (
                <Badge key={level} tone={level === 'emergency' ? 'danger' : level === 'urgent' ? 'notice' : 'neutral'}>
                  {t(`governance.levels.${level}`)}: {g.safety.red_flags_today.by_level[level]}
                </Badge>
              ))}
            </p>
            {g.safety.red_flags_today.rules.length === 0 ? (
              <p className="text-base text-ink-muted">{t('governance.noRedFlags')}</p>
            ) : (
              <ul className="list-disc pl-6 text-base">
                {g.safety.red_flags_today.rules.map((r) => (
                  <li key={r.rule_id}>
                    {r.label} ({r.rule_id}): {r.count}
                  </li>
                ))}
              </ul>
            )}
          </article>
          <GateCard title={t('governance.recallGate')} gate={g.safety.recall_gate} />
        </div>
      </Section>

      <Section title={t('governance.change')}>
        <dl className="grid gap-x-8 gap-y-3 rounded-kiosk border-2 border-line bg-surface p-4 text-body md:grid-cols-2">
          <Item term={t('governance.prompt')}>{g.change.prompt_version}</Item>
          <Item term={t('governance.rules')}>v{g.change.rules_version}</Item>
          <Item term={t('governance.bank')}>v{g.change.bank_version}</Item>
          <Item term={t('governance.models')}>
            {t('governance.modelOrder', g.change.models)}
            <Changed change={g.change.last_changes.model_switch} />
          </Item>
          <Item term={t('governance.killSwitch')}>
            {g.change.kill_switch ? (
              <Badge tone="danger">{t('governance.killOn')}</Badge>
            ) : (
              <span>{t('governance.killOff')}</span>
            )}
            <Changed change={g.change.last_changes.kill_switch} />
          </Item>
          <Item term={t('governance.lastEval')}>
            {g.change.last_eval ? <RunLine run={g.change.last_eval} /> : t('dashboard.evalNone')}
          </Item>
          <Item term={t('governance.waivers')}>
            {g.change.waivers.length === 0 ? (
              t('governance.noWaivers')
            ) : (
              <ul>
                {g.change.waivers.map((w) => (
                  <li key={w.id}>{t('governance.waiverLine', w)}</li>
                ))}
              </ul>
            )}
          </Item>
        </dl>
        <p className="mt-2 text-base text-ink-muted">{t('governance.adminOnly')}</p>
      </Section>

      <Section title={t('governance.testTraffic')}>
        <article className="rounded-kiosk border-2 border-line bg-surface p-4">
          <p className="text-body">
            {t('governance.testToday', { count: g.test_traffic.today })} ·{' '}
            {t('governance.testWindow', {
              days: g.days,
              count: g.test_traffic.window,
            })}
          </p>
          <p className="text-base text-ink-muted">{t('governance.testTrafficHelp')}</p>
        </article>
      </Section>

      <ReportLinks scorer={g.noshow_scorer} />
    </>
  )
}

/** Rates and scores keep 3 decimals (0.810); counts and milliseconds are whole numbers (1858). */
function gateValue(value: number): string {
  return Math.abs(value) >= 10 ? Math.round(value).toLocaleString('en-IN') : value.toFixed(3)
}

/** One plain line on the latest eval run ("exam"), from the report file and the active waivers,
 * with a link to the full report. Safety first; a failed safety gate is named. */
function Verdict({ verdict }: { verdict: ExamVerdict }) {
  const { t } = useTranslation()
  if (!verdict.available) {
    return <p className="mb-6 text-body text-ink-muted">{t('governance.verdictNone')}</p>
  }
  const safe = verdict.safety_failed.length === 0
  const parts: string[] = [
    safe
      ? t('governance.verdictSafetyMet', { count: verdict.safety_total })
      : t('governance.verdictSafetyFailed', {
          names: verdict.safety_failed.join(', '),
        }),
    t('governance.verdictOther', {
      met: verdict.other_met,
      total: verdict.other_total,
    }),
  ]
  if (verdict.waived && verdict.waived_until) {
    parts.push(
      t('governance.verdictWaived', {
        count: verdict.waived,
        date: dayMonth(verdict.waived_until),
      }),
    )
  }
  if (verdict.failed.length) parts.push(t('governance.verdictFailed', { names: verdict.failed.join(', ') }))
  const Icon = safe ? CircleCheck : TriangleAlert
  return (
    <section
      aria-label={t('governance.verdictTitle')}
      className={
        'mb-8 flex flex-wrap items-center justify-between gap-3 rounded-kiosk border-2 border-l-8 bg-surface p-4 ' +
        (safe ? 'border-success' : 'border-danger')
      }
    >
      <p className="flex items-start gap-2 text-body font-semibold">
        <Icon aria-hidden className={'mt-1 size-6 shrink-0 ' + (safe ? 'text-success' : 'text-danger')} />
        <span>
          {t('governance.verdictStart', { date: dayMonth(verdict.date) })} {parts.join('; ')}.
        </span>
      </p>
      <PageLink page="evalReport">{t('board.reportLink')}</PageLink>
    </section>
  )
}

function Item({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="font-semibold">{term}</dt>
      <dd className="flex flex-col gap-1">{children}</dd>
    </div>
  )
}

function Changed({ change }: { change: AuditChange | null }) {
  const { t } = useTranslation()
  const who = useWho()
  return (
    <span className="text-base text-ink-muted">
      {change
        ? t('governance.lastChange', {
            by: who(change),
            at: dateTimeIST(change.at),
          })
        : t('governance.neverChanged')}
    </span>
  )
}

function RunLine({ run }: { run: EvalSummary }) {
  const { t } = useTranslation()
  return (
    <span className="flex flex-wrap items-center gap-2">
      <Badge tone={run.passed ? 'success' : 'danger'}>
        {run.passed ? t('governance.passedRun') : t('governance.failedRun')}
      </Badge>
      <span>
        {run.date} · {run.git_sha.slice(0, 7)}
      </span>
    </span>
  )
}

function GateCard({ title, gate }: { title: string; gate: GateFromReport | null }) {
  const { t } = useTranslation()
  return (
    <article className="rounded-kiosk border-2 border-line bg-surface p-4">
      <h3 className="mb-2 text-body font-semibold">{title}</h3>
      {gate ? (
        <>
          <p className="mb-2 flex items-center gap-2 text-title font-bold">
            {gate.value === null ? t('board.noData') : gateValue(gate.value)}
            <ResultBadge result={gate.result} waiver={gate.waiver} />
          </p>
          <p className="text-base text-ink-muted">
            {gate.gate} · {t('board.from', { source: gate.report })}
          </p>
        </>
      ) : (
        <p className="text-base text-ink-muted">{t('dashboard.evalNone')}</p>
      )}
    </article>
  )
}

function ResultBadge({ result, waiver }: { result: 'passed' | 'failed' | 'waived'; waiver: string | null }) {
  const { t } = useTranslation()
  const tone = result === 'passed' ? 'success' : result === 'waived' ? 'notice' : 'danger'
  return <Badge tone={tone}>{t(`governance.result.${result}`, { waiver: waiver ?? '' })}</Badge>
}

function EvalHistory({ runs }: { runs: EvalSummary[] }) {
  const { t } = useTranslation()
  if (runs.length === 0) return <p className="text-base text-ink-muted">{t('dashboard.evalNone')}</p>
  const labels = runs[0].gates?.map((g) => g.label) ?? []
  return (
    <div className="overflow-x-auto rounded-kiosk border-2 border-line bg-surface">
      <table className="w-full text-left text-base">
        <caption className="p-3 text-left text-body font-semibold">{t('governance.evalHistory')}</caption>
        <thead>
          <tr className="border-b-2 border-line">
            <th scope="col" className="p-2">
              {t('governance.gate')}
            </th>
            {runs.map((run) => (
              <th key={run.name} scope="col" className="p-2">
                <RunLine run={run} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {labels.map((label) => (
            <tr key={label} className="border-b border-line">
              <th scope="row" className="p-2 font-semibold">
                {label}
              </th>
              {runs.map((run) => {
                const gate = run.gates?.find((g) => g.label === label)
                return (
                  <td key={run.name} className="p-2">
                    {gate ? (
                      <span className="flex flex-wrap items-center gap-1">
                        {gate.value === null ? '—' : gateValue(gate.value)}
                        <ResultBadge result={gate.result} waiver={gate.waiver} />
                      </span>
                    ) : (
                      '—'
                    )}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
