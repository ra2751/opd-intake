import { useId, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { BODY_AREAS, MAX_TEXT_CHARS, type BodyArea, type ComplaintRequest } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Label, Textarea } from '@/components/ui/fields'

import { ErrorBanner, Title } from '../Shell'

export function Complaint({
  onSubmit,
  error,
  onRetry,
}: {
  onSubmit: (request: ComplaintRequest) => void
  error: string | null
  onRetry?: () => void
}) {
  const { t } = useTranslation()
  const [area, setArea] = useState<BodyArea | null>(null)
  const [text, setText] = useState('')
  const [problems, setProblems] = useState<{ area?: string; text?: string }>({})
  const textId = useId()
  const areaLabel = useId()

  const submit = (e: FormEvent) => {
    e.preventDefault()
    const found = {
      area: area ? undefined : t('complaint.needArea'),
      text: text.trim().length >= 3 ? undefined : t('complaint.needText'),
    }
    setProblems(found)
    if (area && !found.text) onSubmit({ body_area: area, text: text.trim() })
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-1 flex-col">
      <Title>{t('complaint.title')}</Title>
      {error ? <ErrorBanner message={error} onRetry={onRetry} /> : null}
      <p id={areaLabel} className="mb-3 text-lead font-semibold">
        {t('complaint.where')}
      </p>
      <div
        role="radiogroup"
        aria-labelledby={areaLabel}
        aria-describedby={problems.area ? `${areaLabel}-err` : undefined}
        className="grid grid-cols-2 gap-3"
      >
        {BODY_AREAS.map((a) => (
          <Button
            key={a}
            role="radio"
            aria-checked={area === a}
            variant={area === a ? 'primary' : 'secondary'}
            size="kiosk"
            className={a === 'general' ? 'col-span-2' : ''}
            onClick={() => {
              setArea(a)
              setProblems((p) => ({ ...p, area: undefined })) // fixed, so drop its message
            }}
          >
            {t(`complaint.areas.${a}`)}
          </Button>
        ))}
      </div>
      {problems.area ? (
        <p id={`${areaLabel}-err`} className="mt-2 text-body font-semibold text-danger">
          {problems.area}
        </p>
      ) : null}

      <div className="mt-8">
        <Label htmlFor={textId}>{t('complaint.tell')}</Label>
        <p id={`${textId}-hint`} className="mt-1 mb-2 text-body font-semibold text-notice-ink">
          {t('complaint.hint')}
        </p>
        <Textarea
          id={textId}
          maxLength={MAX_TEXT_CHARS}
          value={text}
          onChange={(e) => {
            setText(e.target.value)
            if (e.target.value.trim().length >= 3) setProblems((p) => ({ ...p, text: undefined }))
          }}
          aria-invalid={problems.text ? true : undefined}
          aria-describedby={`${textId}-hint ${textId}-count${problems.text ? ` ${textId}-err` : ''}`}
        />
        <p id={`${textId}-count`} className="mt-2 text-right text-body text-ink-muted" aria-live="polite">
          {t('complaint.counter', { count: text.length, max: MAX_TEXT_CHARS })}
        </p>
        {problems.text ? (
          <p id={`${textId}-err`} className="text-body font-semibold text-danger">
            {problems.text}
          </p>
        ) : null}
      </div>
      <Button type="submit" className="mt-8 w-full">
        {t('app.continue')}
      </Button>
    </form>
  )
}
