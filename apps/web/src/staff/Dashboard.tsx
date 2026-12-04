import { useTranslation } from 'react-i18next'

import { LoadState, PageLink, Section, StatCard } from './board'
import { mins, outOf5, pct, useBoard } from './boardData'
import { PageTitle } from './ui'

/** OPD KPIs (T12 Part B, Section 5.1): five cards with small trends. */
export function Dashboard() {
  const { t } = useTranslation()
  const kpis = useBoard('kpis', (api) => api.kpis())
  const k = kpis.data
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
              help={t('dashboard.waitHelp', { count: k.wait_minutes.patients })}
              simulated={k.wait_minutes.simulated}
              trend={k.wait_minutes.trend}
              format={mins}
            />
            <StatCard
              title={t('dashboard.consult')}
              value={k.consult_minutes.with_kiosk === null ? null : mins(k.consult_minutes.with_kiosk)}
              help={t('dashboard.consultHelp', {
                count: k.consult_minutes.consults,
                baseline: k.consult_minutes.baseline === null ? t('board.noData') : mins(k.consult_minutes.baseline),
              })}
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
              help={t('dashboard.noShowHelp', { count: k.no_show_rate.appointments })}
              simulated={k.no_show_rate.simulated}
              trend={k.no_show_rate.trend}
              format={pct}
            />
            <StatCard
              title={t('dashboard.allocation')}
              value={k.allocation.eval_top1?.value == null ? null : pct(k.allocation.eval_top1.value)}
              help={
                k.allocation.eval_top1
                  ? `${t('dashboard.evalTop1')} · ${t('board.from', { source: k.allocation.eval_top1.report })}`
                  : t('dashboard.evalNone')
              }
              simulated={k.allocation.override.simulated}
              trend={k.allocation.override.trend}
              format={pct}
            >
              <p className="text-base">
                <span className="font-semibold">{t('dashboard.overrideRate')}: </span>
                {k.allocation.override.value === null ? t('board.noData') : pct(k.allocation.override.value)}
                <span className="text-ink-muted"> · {t('dashboard.overrideHelp', { count: k.allocation.override.decided })}</span>
              </p>
            </StatCard>
            <StatCard
              title={t('dashboard.satisfaction')}
              value={k.satisfaction.value === null ? null : outOf5(k.satisfaction.value)}
              help={t('dashboard.satisfactionHelp', { count: k.satisfaction.ratings })}
              simulated={k.satisfaction.simulated}
              trend={k.satisfaction.trend}
              format={outOf5}
            />
          </div>
          <Section title={t('board.links')}>
            <ul className="flex flex-wrap gap-4">
              <li>
                <PageLink page="evalReport">{t('board.reportLink')}</PageLink>
              </li>
              <li>
                <PageLink page="modelCard">{t('board.modelCardLink')}</PageLink>
              </li>
            </ul>
          </Section>
        </>
      )}
    </>
  )
}
