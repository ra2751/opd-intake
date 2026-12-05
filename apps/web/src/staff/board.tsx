import { CircleCheck, CircleMinus, TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { ErrorBanner } from '@/kiosk/Shell'
import { cn } from '@/lib/utils'

import type { ScorerStatus, TrendPoint, TrendStatus } from './api'
import { PAGES } from './guard'
import { navigate } from './router'
import { Badge } from './ui'

// Shared pieces of the manager console (T12 Part B). Every number shown comes from the API,
// which reads it from a database table or an eval report. A value built from simulated data
// carries the "Simulated" badge.

export function LoadState({ error }: { error: boolean }) {
  const { t } = useTranslation()
  if (error) return <ErrorBanner message={t('board.failedToLoad')} />
  return <p className="text-body text-ink-muted">{t('staff.loading')}</p>
}

export function SimulatedBadge({ show }: { show: boolean }) {
  const { t } = useTranslation()
  if (!show) return null
  return (
    <span title={t('board.simulatedHelp')}>
      <Badge tone="notice">{t('board.simulated')}</Badge>
      <span className="sr-only"> – {t('board.simulatedHelp')}</span>
    </span>
  )
}

export function Section({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section aria-label={title} className="mb-8">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-lead font-bold">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  )
}

/** Improving, Stable or Needs attention: always the word with an icon, never colour alone. */
export function StatusWord({ status }: { status: TrendStatus }) {
  const { t } = useTranslation()
  const look = {
    improving: {
      Icon: CircleCheck,
      className: 'border-success/40 bg-success-soft text-success',
    },
    stable: {
      Icon: CircleMinus,
      className: 'border-line-strong bg-canvas text-ink',
    },
    attention: {
      Icon: TriangleAlert,
      className: 'border-notice-ink/50 bg-notice-soft text-notice-ink',
    },
  } as const
  if (status === null) return <span className="text-base text-ink-muted">{t('board.status.none')}</span>
  const { Icon, className } = look[status]
  return (
    <span
      title={t('board.statusHelp')}
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-base font-semibold',
        className,
      )}
    >
      <Icon aria-hidden className="size-4 shrink-0" />
      {t(`board.status.${status}`)}
      <span className="sr-only"> – {t('board.statusHelp')}</span>
    </span>
  )
}

/** One KPI: a heading, the big value with its status word, a plain-English line, the "so what"
 * line, and an optional small trend. */
export function StatCard({
  title,
  value,
  help,
  status,
  soWhat,
  simulated = false,
  trend,
  format,
  children,
}: {
  title: string
  value: string | null
  help?: string
  status?: TrendStatus
  soWhat?: string
  simulated?: boolean
  trend?: TrendPoint[]
  format?: (value: number) => string
  children?: ReactNode
}) {
  const { t } = useTranslation()
  return (
    <article className="flex flex-col gap-2 rounded-kiosk border-2 border-line bg-surface p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="text-body font-semibold">{title}</h3>
        <SimulatedBadge show={simulated} />
      </div>
      <p className="flex flex-wrap items-center gap-3">
        <span className="text-title font-bold">{value ?? t('board.noData')}</span>
        {status !== undefined && value !== null ? <StatusWord status={status} /> : null}
      </p>
      {help ? <p className="text-base text-ink-muted">{help}</p> : null}
      {soWhat ? <p className="text-base font-semibold text-ink">{soWhat}</p> : null}
      {children}
      {trend && format ? <Trend name={title} points={trend} format={format} /> : null}
    </article>
  )
}

/** A small bar trend. The bars are decoration; the same numbers are in a table for screen
 * readers. A day without data is a short grey mark, never a zero bar. */
export function Trend({
  name,
  points,
  format,
}: {
  name: string
  points: TrendPoint[]
  format: (value: number) => string
}) {
  const { t } = useTranslation()
  const values = points.map((p) => p.value).filter((v): v is number => v !== null)
  const top = Math.max(...values, 0) || 1
  const width = 12
  const gap = 4
  const height = 36
  return (
    <div>
      <p className="mb-1 text-sm text-ink-muted" aria-hidden>
        {t('board.trend', { days: points.length })}
      </p>
      <svg
        aria-hidden
        width={points.length * (width + gap)}
        height={height}
        viewBox={`0 0 ${points.length * (width + gap)} ${height}`}
      >
        {points.map((p, i) => {
          const h = p.value === null ? 2 : Math.max(3, (p.value / top) * (height - 2))
          return (
            <rect
              key={p.date}
              x={i * (width + gap)}
              y={height - h}
              width={width}
              height={h}
              rx={2}
              className={cn(p.value === null ? 'fill-line-strong' : 'fill-primary')}
            />
          )
        })}
      </svg>
      <table className="sr-only">
        <caption>{t('board.trendTable', { name })}</caption>
        <thead>
          <tr>
            <th scope="col">{t('board.day')}</th>
            <th scope="col">{t('board.value')}</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.date}>
              <td>{p.date}</td>
              <td>{p.value === null ? t('board.noData') : format(p.value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** A link to another staff page (client-side navigation, real href for new tabs). */
export function PageLink({ page, children }: { page: keyof typeof PAGES; children: ReactNode }) {
  return (
    <a
      href={PAGES[page].path}
      onClick={(e) => {
        e.preventDefault()
        navigate(PAGES[page].path)
      }}
      className="inline-flex min-h-12 items-center rounded-kiosk px-2 text-body font-semibold text-primary underline underline-offset-4 hover:bg-primary-soft"
    >
      {children}
    </a>
  )
}

/** The two report links (latest eval report, no-show model card), with a three-line plain
 * summary of the model card: what it does, its status (the real scorer state) and its limit. */
export function ReportLinks({ scorer }: { scorer: ScorerStatus }) {
  const { t } = useTranslation()
  const status =
    scorer.method === 'model'
      ? t('board.modelCard.model', { version: scorer.version })
      : scorer.latest_model
        ? t('board.modelCard.failed')
        : t('board.modelCard.none')
  return (
    <Section title={t('board.links')}>
      <ul className="grid gap-4 md:grid-cols-2">
        <li className="rounded-kiosk border-2 border-line bg-surface p-4">
          <p className="px-2 text-body font-semibold">{t('reports.evalTitle')}</p>
          <PageLink page="evalReport">{t('board.reportLink')}</PageLink>
        </li>
        <li className="rounded-kiosk border-2 border-line bg-surface p-4">
          <PageLink page="modelCard">{t('board.modelCardLink')}</PageLink>
          <ul className="mt-2 flex flex-col gap-1 px-2 text-base" aria-label={t('board.modelCardLink')}>
            <li>{t('board.modelCard.what')}</li>
            <li className="font-semibold">{status}</li>
            <li>{t('board.modelCard.limit')}</li>
          </ul>
        </li>
      </ul>
    </Section>
  )
}
