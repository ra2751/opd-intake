import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { ErrorBanner } from '@/kiosk/Shell'

import { useAuth } from './auth'
import { errorText } from './boardData'
import { Notice, RadioCards, ReasonField } from './ui'

const SCORES = ['1', '2', '3', '4', '5'] as const

/** "How well is this tool working for you?" – a 1-5 rating with an optional comment. Feeds the
 * staff satisfaction card on the manager's dashboard. */
export function FeedbackWidget() {
  const { t } = useTranslation()
  const { api, guard } = useAuth()
  const [score, setScore] = useState<(typeof SCORES)[number] | null>(null)
  const [comment, setComment] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const send = useMutation({
    mutationFn: () => guard(() => api!.staffFeedback(Number(score), comment.trim() || undefined)),
  })
  return (
    <section aria-label={t('feedback.title')} className="mt-10 rounded-kiosk border-2 border-line bg-surface p-4">
      <h2 className="text-body font-semibold">{t('feedback.title')}</h2>
      <p className="mb-3 text-base text-ink-muted">{t('feedback.help')}</p>
      {send.isSuccess ? (
        <Notice>{t('feedback.thanks')}</Notice>
      ) : (
        <div className="flex flex-col gap-3">
          {send.error ? <ErrorBanner message={errorText(send.error, t('error.generic'))} /> : null}
          <div className="max-w-xl">
            <RadioCards
              label={t('feedback.title')}
              options={SCORES.map((s) => ({ value: s, label: t('feedback.score', { score: s }) }))}
              value={score}
              onChange={(v) => {
                setScore(v)
                setProblem(null)
              }}
              error={problem}
            />
          </div>
          <div className="max-w-xl">
            <ReasonField label={t('feedback.comment')} hint={t('feedback.commentHint')} value={comment} onChange={setComment} />
          </div>
          <Button
            size="md"
            variant="secondary"
            className="self-start"
            disabled={send.isPending}
            onClick={() => (score ? send.mutate() : setProblem(t('feedback.needScore')))}
          >
            {send.isPending ? t('staff.saving') : t('feedback.submit')}
          </Button>
        </div>
      )}
    </section>
  )
}
