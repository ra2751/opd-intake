import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { ErrorBanner } from '@/kiosk/Shell'

import type { Clinic, QueueCase } from './api'
import { useAuth } from './auth'
import { LoadState, Section, SimulatedBadge } from './board'
import { errorText, pct, useBoard } from './boardData'
import { dateIST, dateTimeIST } from './format'
import { Badge, Notice, PageTitle, RadioCards, ReasonField } from './ui'

/** The Learning panel and review screen (T12 Part B, Section 5.4). Override rate by week, top
 * reasons (staff and doctor thumbs-down), queue size by reason, then the queue itself, high
 * priority first, where a reviewer marks the correct clinic and adds a note (audited). */
export function Learning() {
  const { t } = useTranslation()
  const panel = useBoard('learning', (api) => api.learningPanel())
  const queue = useBoard('learningQueue', (api) => api.learningQueue())
  const clinics = useBoard('targets', (api) => api.queue().then((q) => q.targets), 300_000)
  const [reviewing, setReviewing] = useState<QueueCase | null>(null)
  const [saved, setSaved] = useState(false)
  const p = panel.data
  const names = Object.fromEntries((clinics.data ?? []).map((c) => [c.code, c.name]))
  const clinicName = (code: string | null) => (code ? (names[code] ?? code) : '')

  return (
    <>
      <PageTitle>{t('learning.title')}</PageTitle>
      {saved ? <Notice>{t('learning.saved')}</Notice> : null}
      {!p ? (
        <LoadState error={panel.isError} />
      ) : (
        <>
          <section
            aria-label={t('learning.topThree')}
            className="mb-6 flex flex-col gap-3 rounded-kiosk border-2 border-line bg-surface p-4"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <p className="text-lead font-bold" role="status">
                {p.queue_pending_total === 0
                  ? t('learning.waitingNone')
                  : p.queue_oldest_days
                    ? t('learning.waiting', {
                        count: p.queue_pending_total,
                        days: p.queue_oldest_days,
                      })
                    : t('learning.waitingToday', {
                        count: p.queue_pending_total,
                      })}
              </p>
              <SimulatedBadge show={p.queue_simulated} />
            </div>
            <h2 className="text-body font-semibold">{t('learning.topThree')}</h2>
            {p.top_override_reasons.length === 0 ? (
              <p className="text-base text-ink-muted">{t('learning.noReasons')}</p>
            ) : (
              <ol className="flex list-decimal flex-col gap-1 pl-6 text-body">
                {p.top_override_reasons.slice(0, 3).map((r) => (
                  <li key={r.reason}>
                    {r.reason === '(no reason given)'
                      ? t('learning.noReasonGiven', { count: r.count })
                      : t('learning.reasonSentence', {
                          count: r.count,
                          reason: sentence(r.reason),
                        })}
                  </li>
                ))}
              </ol>
            )}
          </section>
          <div className="mb-8 grid gap-4 md:grid-cols-2">
            <Card title={t('learning.overrideByWeek')}>
              {p.override_rate_by_week.length === 0 ? (
                <p className="text-base text-ink-muted">{t('learning.noReasons')}</p>
              ) : (
                <ul className="text-base">
                  {p.override_rate_by_week.map((w) => (
                    <li key={w.week_start} className="flex justify-between gap-4 border-b border-line py-1">
                      <span>{t('learning.week', { date: dateIST(w.week_start) })}</span>
                      <span className="font-semibold">
                        {t('learning.weekLine', {
                          rate: pct(w.override_rate),
                          overridden: w.overridden,
                          decided: w.decided,
                        })}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title={t('learning.doctorReasons')}>
              <CountList
                items={p.doctor_thumbs_down_by_reason.map((r) => ({
                  key: r.code,
                  text: r.text,
                  count: r.count,
                }))}
              />
            </Card>
            <Card title={t('learning.queueByReason')}>
              <CountList
                items={p.queue_pending_by_reason.map((r) => ({
                  key: r.code,
                  text: r.text,
                  count: r.count,
                }))}
              />
            </Card>
          </div>
        </>
      )}

      <Section title={t('learning.queue', { count: queue.data?.count ?? 0 })}>
        <p className="mb-3 text-base text-ink-muted">{t('learning.queueHelp')}</p>
        {!queue.data ? (
          <LoadState error={queue.isError} />
        ) : queue.data.items.length === 0 ? (
          <p className="text-body">{t('learning.queueEmpty')}</p>
        ) : (
          <ul className="flex flex-col gap-3">
            {queue.data.items.map((item) => (
              <li key={item.session_id} className="rounded-kiosk border-2 border-line bg-surface p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="flex flex-col gap-1 text-base">
                    <p className="flex flex-wrap items-center gap-2">
                      {item.priority === 'high' ? <Badge tone="danger">{t('learning.high')}</Badge> : null}
                      {item.reasons.map((r) => (
                        <Badge key={r.code} tone="neutral">
                          {r.text}
                        </Badge>
                      ))}
                    </p>
                    <p className="text-sm text-ink-muted">{dateTimeIST(item.created_at)}</p>
                    {item.doctor_card?.chief_complaint ? (
                      <p>
                        {t('learning.complaint', {
                          text: item.doctor_card.chief_complaint,
                        })}
                      </p>
                    ) : null}
                    {item.suggested_target ? (
                      <p>
                        {t('learning.suggested', {
                          clinic: clinicName(item.suggested_target),
                        })}
                      </p>
                    ) : null}
                    {item.final_target && item.final_target !== item.suggested_target ? (
                      <p>
                        {t('learning.staffChose', {
                          clinic: clinicName(item.final_target),
                        })}
                        {item.override_reason ? ` – ${item.override_reason}` : ''}
                      </p>
                    ) : null}
                  </div>
                  <Button
                    size="md"
                    variant="secondary"
                    onClick={() => {
                      setSaved(false)
                      setReviewing(item)
                    }}
                    aria-label={`${t('learning.review')}: ${item.doctor_card?.chief_complaint ?? item.session_id.slice(0, 8)}`}
                  >
                    {t('learning.review')}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>
      {reviewing ? (
        <ReviewDialog
          item={reviewing}
          clinics={clinics.data ?? []}
          onClose={() => setReviewing(null)}
          onSaved={() => {
            setReviewing(null)
            setSaved(true)
          }}
        />
      ) : null}
    </>
  )
}

/** The API lower-cases reasons to group them; start the quoted sentence with a capital. */
function sentence(reason: string): string {
  return reason.charAt(0).toUpperCase() + reason.slice(1)
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <article className="rounded-kiosk border-2 border-line bg-surface p-4">
      <h2 className="mb-2 text-body font-semibold">{title}</h2>
      {children}
    </article>
  )
}

function CountList({ items }: { items: { key: string; text: string; count: number }[] }) {
  const { t } = useTranslation()
  if (items.length === 0) return <p className="text-base text-ink-muted">{t('learning.noReasons')}</p>
  return (
    <ul className="text-base">
      {items.map((i) => (
        <li key={i.key} className="flex justify-between gap-4 border-b border-line py-1">
          <span>{i.text}</span>
          <span className="font-semibold">{i.count}</span>
        </li>
      ))}
    </ul>
  )
}

function ReviewDialog({
  item,
  clinics,
  onClose,
  onSaved,
}: {
  item: QueueCase
  clinics: Clinic[]
  onClose: () => void
  onSaved: () => void
}) {
  const { t } = useTranslation()
  const { api, guard } = useAuth()
  const queryClient = useQueryClient()
  const [clinic, setClinic] = useState<string | null>(item.final_target ?? item.suggested_target)
  const [note, setNote] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: () =>
      guard(() =>
        api!.review(
          item.session_id,
          note.trim() ? { correct_target: clinic!, note: note.trim() } : { correct_target: clinic! },
        ),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['board'] })
      onSaved()
    },
  })
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={t('learning.reviewTitle')}
      description={item.doctor_card?.chief_complaint ?? undefined}
      className="max-h-[92dvh] w-[min(94vw,46rem)] overflow-y-auto"
    >
      {save.error ? <ErrorBanner message={errorText(save.error, t('error.generic'))} /> : null}
      <RadioCards
        label={t('learning.correctClinic')}
        options={clinics.map((c) => ({ value: c.code, label: c.name }))}
        value={clinic}
        onChange={(v) => {
          setClinic(v)
          setProblem(null)
        }}
        error={problem}
      />
      <ReasonField label={t('learning.note')} hint={t('learning.noteHint')} value={note} onChange={setNote} max={500} />
      <div className="flex flex-wrap justify-end gap-3">
        <Button variant="quiet" size="md" onClick={onClose}>
          {t('staff.cancel')}
        </Button>
        <Button
          size="md"
          disabled={save.isPending}
          onClick={() => (clinic ? save.mutate() : setProblem(t('learning.clinicNeeded')))}
        >
          {save.isPending ? t('staff.saving') : t('learning.submit')}
        </Button>
      </div>
    </Dialog>
  )
}
