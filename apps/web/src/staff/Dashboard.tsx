import { ChevronRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { AlertSummary, Kpis } from './api'
import { LoadState, ReportLinks, Section, SimulatedBadge, StatCard } from './board'
import { mins, outOf5, pct, useBoard } from './boardData'
import { PAGES } from './guard'
import { navigate } from './router'
import { PageTitle } from './ui'

/** OPD KPIs (T12 Part B, Section 5.1; step 2c): five cards, each with a status word from its
 * 7-day trend and a "so what" line from real data, then the safety-alert numbers (linking to
 * the Front desk) and the report links. */
export function Dashboard() {
  const { t } = useTranslation()
  const kpis = useBoard('kpis', (api) => api.kpis())
  const k = kpis.data
  const consult = k ? consultChange(k) : null
  return (
    <>
      <PageTitle sub={k ? t('board.window', { days: k.days, from: k.from, to: k.to }) : undefined}>
        {t('dashboard.title')}
      </PageTitle>
      {!k ? (
        <LoadState error={kpis.isError} />
      ) : (
        <>
          <div className="mb-8 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            <StatCard
              title={t('dashboard.wait')}
              value={k.wait_minutes.value === null ? null : mins(k.wait_minutes.value)}
              status={k.wait_minutes.status}
              help={t('dashboard.waitHelp', { count: k.wait_minutes.patients })}
              soWhat={k.wait_minutes.detail.of ? t('dashboard.waitSoWhat', k.wait_minutes.detail) : undefined}
              simulated={k.wait_minutes.simulated}
              trend={k.wait_minutes.trend}
              format={mins}
            />
            <StatCard
              title={t('dashboard.consult')}
              value={k.consult_minutes.with_kiosk === null ? null : mins(k.consult_minutes.with_kiosk)}
              status={k.consult_minutes.status}
              help={t('dashboard.consultHelp', {
                count: k.consult_minutes.consults,
                baseline: k.consult_minutes.baseline === null ? t('board.noData') : mins(k.consult_minutes.baseline),
              })}
              soWhat={
                consult === null
                  ? undefined
                  : consult.direction === 'same'
                    ? t('dashboard.consultSame')
                    : t(consult.direction === 'shorter' ? 'dashboard.consultShorter' : 'dashboard.consultLonger', {
                        diff: mins(consult.diff),
                      })
              }
              simulated={k.consult_minutes.simulated}
              trend={k.consult_minutes.trend}
              format={mins}
            >
              <dl className="grid grid-cols-2 gap-2 text-base">
                <div>
                  <dt className="text-ink-muted">{t('dashboard.withKiosk')}</dt>
                  <dd className="font-semibold">
                    {k.consult_minutes.with_kiosk === null ? t('board.noData') : mins(k.consult_minutes.with_kiosk)}
                  </dd>
                </div>
                <div>
                  <dt className="text-ink-muted">{t('dashboard.baselineLabel')}</dt>
                  <dd className="font-semibold">
                    {k.consult_minutes.baseline === null ? t('board.noData') : mins(k.consult_minutes.baseline)}
                  </dd>
                </div>
              </dl>
              {k.consult_minutes.baseline_note ? (
                <p className="text-sm text-ink-muted">{k.consult_minutes.baseline_note}</p>
              ) : null}
            </StatCard>
            <StatCard
              title={t('dashboard.noShow')}
              value={k.no_show_rate.value === null ? null : pct(k.no_show_rate.value)}
              status={k.no_show_rate.status}
              help={t('dashboard.noShowHelp', {
                count: k.no_show_rate.appointments,
              })}
              soWhat={k.no_show_rate.detail.of ? t('dashboard.noShowSoWhat', k.no_show_rate.detail) : undefined}
              simulated={k.no_show_rate.simulated}
              trend={k.no_show_rate.trend}
              format={pct}
            />
            <StatCard
              title={t('dashboard.allocation')}
              value={k.allocation.eval_top1?.value == null ? null : pct(k.allocation.eval_top1.value)}
              status={k.allocation.status}
              help={
                k.allocation.eval_top1
                  ? `${t('dashboard.evalTop1')} · ${t('board.from', { source: k.allocation.eval_top1.report })}`
                  : t('dashboard.evalNone')
              }
              soWhat={k.allocation.detail.of ? t('dashboard.allocationSoWhat', k.allocation.detail) : undefined}
              simulated={k.allocation.override.simulated}
              trend={k.allocation.override.trend}
              format={pct}
            >
              <p className="text-base">
                <span className="font-semibold">{t('dashboard.overrideRate')}: </span>
                {k.allocation.override.value === null ? t('board.noData') : pct(k.allocation.override.value)}
                <span className="text-ink-muted">
                  {' '}
                  ·{' '}
                  {t('dashboard.overrideHelp', {
                    count: k.allocation.override.decided,
                  })}
                </span>
              </p>
            </StatCard>
            <StatCard
              title={t('dashboard.satisfaction')}
              value={k.satisfaction.value === null ? null : outOf5(k.satisfaction.value)}
              status={k.satisfaction.status}
              help={t('dashboard.satisfactionHelp', {
                count: k.satisfaction.ratings,
              })}
              soWhat={k.satisfaction.detail.of ? t('dashboard.satisfactionSoWhat', k.satisfaction.detail) : undefined}
              simulated={k.satisfaction.simulated}
              trend={k.satisfaction.trend}
              format={outOf5}
            />
          </div>
          <Alerts alerts={k.alerts} days={k.days} />
          <ReportLinks scorer={k.noshow_scorer} />
        </>
      )}
    </>
  )
}

/** Consult minutes with the kiosk against the baseline; under half a minute counts as the same. */
function consultChange(k: Kpis): { direction: 'shorter' | 'longer' | 'same'; diff: number } | null {
  const { with_kiosk: now, baseline } = k.consult_minutes
  if (now === null || baseline === null) return null
  const diff = Math.round((now - baseline) * 10) / 10
  if (Math.abs(diff) < 0.5) return { direction: 'same', diff: 0 }
  return { direction: diff < 0 ? 'shorter' : 'longer', diff: Math.abs(diff) }
}

/** Two numbers from the alert data, each a link to the Front desk (where alerts are handled). */
function Alerts({ alerts, days }: { alerts: AlertSummary; days: number }) {
  const { t } = useTranslation()
  return (
    <Section title={t('dashboard.alerts')} aside={<SimulatedBadge show={alerts.open_simulated || alerts.simulated} />}>
      <ul className="grid gap-4 md:grid-cols-2">
        <AlertTile label={t('dashboard.alertsOpen')} value={String(alerts.open_now)} danger={alerts.open_now > 0} />
        <AlertTile
          label={t('dashboard.alertsAck')}
          value={alerts.avg_ack_minutes === null ? t('board.noData') : mins(alerts.avg_ack_minutes)}
          help={t('dashboard.alertsAckHelp', {
            count: alerts.acknowledged,
            days,
          })}
        />
      </ul>
    </Section>
  )
}

function AlertTile({
  label,
  value,
  help,
  danger = false,
}: {
  label: string
  value: string
  help?: string
  danger?: boolean
}) {
  const { t } = useTranslation()
  return (
    <li>
      <a
        href={PAGES.desk.path}
        onClick={(e) => {
          e.preventDefault()
          navigate(PAGES.desk.path)
        }}
        className={
          'flex min-h-12 flex-wrap items-center justify-between gap-3 rounded-kiosk border-2 bg-surface p-4 hover:bg-primary-soft ' +
          (danger ? 'border-l-8 border-danger' : 'border-line')
        }
      >
        <span className="flex flex-col gap-1">
          <span className="text-body font-semibold text-ink">{label}</span>
          <span className={'text-title font-bold ' + (danger ? 'text-danger' : 'text-ink')}>{value}</span>
          {help ? <span className="text-base text-ink-muted">{help}</span> : null}
        </span>
        <span className="flex items-center gap-1 text-base font-semibold text-primary underline underline-offset-4">
          {t('dashboard.alertsGo')}
          <ChevronRight aria-hidden className="size-5" />
        </span>
      </a>
    </li>
  )
}
