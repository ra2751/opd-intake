import { useTranslation } from 'react-i18next'

import type { SummaryStep } from '@/api/types'
import { Button } from '@/components/ui/button'

import { ErrorBanner, Title } from '../Shell'

/** The patient's own words and answers, as the API built them, line by line. */
export function Summary({
  step,
  onConfirm,
  onWrong,
  error,
  onRetry,
}: {
  step: SummaryStep
  onConfirm: () => void
  onWrong: () => void
  error: string | null
  onRetry?: () => void
}) {
  const { t } = useTranslation()
  const lines = step.patient_summary.split('\n').filter(Boolean)
  return (
    <>
      <Title>{t('summary.title')}</Title>
      {error ? <ErrorBanner message={error} onRetry={onRetry} /> : null}
      <div className="mb-6 rounded-kiosk border-2 border-line bg-surface p-6 text-lead">
        {lines.map((line, i) =>
          line.startsWith('- ') ? (
            <p key={i} className="ml-4 border-l-4 border-line pl-4">
              {line.slice(2)}
            </p>
          ) : (
            <p key={i} className="mt-3 first:mt-0">
              {line}
            </p>
          ),
        )}
      </div>
      <p className="mb-8 text-lead">
        {t('summary.clinic')}: <strong>{step.routed_target_name}</strong>
      </p>
      {step.needs_review ? (
        <p className="mb-8 rounded-kiosk border-2 border-notice-ink/40 bg-notice-soft p-4 text-lead text-notice-ink">
          {t('summary.review')}
        </p>
      ) : null}
      <div className="mt-auto grid gap-4 sm:grid-cols-2">
        <Button onClick={onConfirm}>{t('summary.confirm')}</Button>
        <Button variant="secondary" onClick={onWrong}>
          {t('summary.wrong')}
        </Button>
      </div>
    </>
  )
}
