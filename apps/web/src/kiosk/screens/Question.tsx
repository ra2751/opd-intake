import { Check } from 'lucide-react'
import { useId, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import {
  MAX_TEXT_CHARS,
  NONE_OF_THESE,
  type AnswerRequest,
  type QuestionStep,
} from '@/api/types'
import { Button } from '@/components/ui/button'
import { Label, Textarea } from '@/components/ui/fields'
import { cn } from '@/lib/utils'

import { toggleSign } from '../logic'
import { ChoiceList, ErrorBanner, Title } from '../Shell'

interface Props {
  step: QuestionStep
  onAnswer: (request: AnswerRequest) => void
  error: string | null
  onRetry?: () => void
}

export function Question({ step, onAnswer, error, onRetry }: Props) {
  const { t } = useTranslation()
  const number = t('question.number', { n: step.number })
  if (step.multi_select) return <Checklist step={step} onAnswer={onAnswer} error={error} onRetry={onRetry} />
  return (
    <>
      <p className="mb-2 text-lead font-semibold text-ink-muted">{number}</p>
      <Title>{step.text}</Title>
      {error ? <ErrorBanner message={error} onRetry={onRetry} /> : null}
      {step.options ? (
        // The API always includes a neutral choice ("Not sure", "Doesn't apply to me").
        <ChoiceList
          label={step.text}
          options={step.options}
          onChoose={(answer) => onAnswer({ question_id: step.question_id, answer })}
        />
      ) : (
        <FreeText step={step} onAnswer={onAnswer} />
      )}
    </>
  )
}

function FreeText({ step, onAnswer }: { step: QuestionStep; onAnswer: Props['onAnswer'] }) {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const id = useId()
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (text.trim()) onAnswer({ question_id: step.question_id, answer: text.trim() })
  }
  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <Label htmlFor={id} className="sr-only">
        {step.text}
      </Label>
      <p id={`${id}-hint`} className="text-body text-ink-muted">
        {t('question.freeHint')} <strong className="text-notice-ink">{t('complaint.hint')}</strong>
      </p>
      <Textarea
        id={id}
        maxLength={MAX_TEXT_CHARS}
        value={text}
        onChange={(e) => setText(e.target.value)}
        aria-describedby={`${id}-hint ${id}-count`}
      />
      <p id={`${id}-count`} className="text-right text-body text-ink-muted">
        {t('complaint.counter', { count: text.length, max: MAX_TEXT_CHARS })}
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Button type="submit" disabled={!text.trim()}>
          {t('question.next')}
        </Button>
        <Button
          variant="secondary"
          onClick={() => onAnswer({ question_id: step.question_id, answer: t('question.nothingElse') })}
        >
          {t('question.nothingElse')}
        </Button>
      </div>
    </form>
  )
}

function Checklist({ step, onAnswer, error, onRetry }: Props) {
  const { t } = useTranslation()
  const [selected, setSelected] = useState<string[]>([])
  const options = step.options ?? []
  const signs = options.filter((o) => o !== NONE_OF_THESE)
  const groupId = useId()
  return (
    <>
      <p className="mb-2 text-lead font-semibold text-ink-muted">
        {t('question.number', { n: step.number })} · {t('checklist.title')}
      </p>
      <Title sub={t('checklist.pick')}>{step.text}</Title>
      {error ? <ErrorBanner message={error} onRetry={onRetry} /> : null}
      <div role="group" aria-labelledby={groupId} className="flex flex-col gap-3">
        <span id={groupId} className="sr-only">
          {step.text}
        </span>
        {[...signs, ...(options.includes(NONE_OF_THESE) ? [NONE_OF_THESE] : [])].map((option) => {
          const on = selected.includes(option)
          return (
            <button
              key={option}
              type="button"
              role="checkbox"
              aria-checked={on}
              onClick={() => setSelected((s) => toggleSign(s, option))}
              className={cn(
                'flex min-h-16 w-full items-center gap-4 rounded-kiosk border-2 px-5 py-3 text-left text-lead',
                'transition-colors duration-75 active:translate-y-px',
                on ? 'border-primary bg-primary-soft font-semibold' : 'border-line-strong bg-surface',
                option === NONE_OF_THESE && 'mt-3',
              )}
            >
              <span
                aria-hidden
                className={cn(
                  'flex size-9 shrink-0 items-center justify-center rounded-md border-2',
                  on ? 'border-primary bg-primary text-white' : 'border-line-strong bg-surface',
                )}
              >
                {on ? <Check className="size-6" /> : null}
              </span>
              {option}
            </button>
          )
        })}
      </div>
      <p className="mt-4 text-body text-ink-muted" aria-live="polite">
        {t('checklist.selected', { count: selected.length })}
      </p>
      <Button
        className="mt-6 w-full"
        disabled={selected.length === 0}
        onClick={() => onAnswer({ question_id: step.question_id, selected })}
      >
        {t('app.continue')}
      </Button>
    </>
  )
}
