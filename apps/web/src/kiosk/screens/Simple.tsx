import { useTranslation } from 'react-i18next'

import type { FollowUpDetails, FollowUpPrompt } from '@/api/types'
import { Button } from '@/components/ui/button'

import { ChoiceList, ErrorBanner, Title } from '../Shell'

// Short screens: follow-up, consent, consent declined, "something is wrong", error, emergency.

export function FollowUp({
  prompt,
  onAnswer,
}: {
  prompt: FollowUpPrompt
  onAnswer: (answer: 'yes' | 'no') => void
}) {
  const { t } = useTranslation()
  return (
    <>
      <Title>{prompt.question}</Title>
      <ChoiceList
        label={prompt.question}
        options={[t('followUp.yes'), t('followUp.no')]}
        onChoose={(choice) => onAnswer(choice === t('followUp.yes') ? 'yes' : 'no')}
      />
    </>
  )
}

/** After "Yes, it's a follow-up": which clinic (and last doctor) will be booked. */
export function FollowUpConfirm({
  details,
  onConfirm,
  onChange,
}: {
  details: FollowUpDetails
  onConfirm: () => void
  onChange: () => void
}) {
  const { t } = useTranslation()
  const title = details.practitioner_name
    ? t('followUp.confirmTitle', { clinic: details.target_name, doctor: details.practitioner_name })
    : t('followUp.confirmTitleNoDoctor', { clinic: details.target_name })
  return (
    <>
      <Title>{title}</Title>
      <p className="mb-4 text-lead">{t('followUp.confirmBody')}</p>
      <p className="mb-10 text-body text-ink-muted">{t('followUp.changeHint')}</p>
      <div className="mt-auto grid gap-4 sm:grid-cols-2">
        <Button onClick={onConfirm}>{t('followUp.confirm')}</Button>
        <Button variant="secondary" onClick={onChange}>
          {t('followUp.change')}
        </Button>
      </div>
    </>
  )
}

export function Consent({
  onAnswer,
  error,
  onRetry,
}: {
  onAnswer: (accepted: boolean) => void
  error: string | null
  onRetry?: () => void
}) {
  const { t } = useTranslation()
  return (
    <>
      <Title>{t('consent.title')}</Title>
      {error ? <ErrorBanner message={error} onRetry={onRetry} /> : null}
      <div className="mb-10 flex flex-col gap-5 rounded-kiosk border-2 border-line bg-surface p-6 text-lead">
        <p>{t('consent.p1')}</p>
        <p>{t('consent.p2')}</p>
        <p>{t('consent.p3')}</p>
        <p>{t('consent.p4')}</p>
      </div>
      <div className="mt-auto grid gap-4 sm:grid-cols-2">
        <Button onClick={() => onAnswer(true)}>{t('consent.agree')}</Button>
        <Button variant="secondary" onClick={() => onAnswer(false)}>
          {t('consent.disagree')}
        </Button>
      </div>
    </>
  )
}

export function Message({
  title,
  body,
  action,
  onAction,
}: {
  title: string
  body: string
  action: string
  onAction: () => void
}) {
  return (
    <>
      <Title>{title}</Title>
      <p className="mb-10 text-lead">{body}</p>
      <Button onClick={onAction} className="mt-auto w-full">
        {action}
      </Button>
    </>
  )
}

export function Emergency({ onStaffDone }: { onStaffDone: () => void }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-1 flex-col justify-center gap-8" role="alert">
      <Title>{t('emergency.title')}</Title>
      <p className="text-title font-semibold">{t('emergency.body')}</p>
      <p className="text-lead">{t('emergency.worse')}</p>
      <Button variant="onDanger" size="md" onClick={onStaffDone} className="mt-16 self-end">
        {t('emergency.staffDone')}
      </Button>
    </div>
  )
}
