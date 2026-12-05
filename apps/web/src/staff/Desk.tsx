import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock, TriangleAlert } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { ErrorBanner } from '@/kiosk/Shell'
import { cn } from '@/lib/utils'

import type { Alert, Clinic, NoShow, QueueItem } from './api'
import { useAuth } from './auth'
import { timeIST } from './format'
import { Badge, Notice, PageTitle, PatientLine, RadioCards, ReasonField } from './ui'

const UNSURE_RULE = 'UNSURE-DANGER-SIGN'

export const POLL_MS = 5_000
const MIN_REASON = 3

type Action =
  | { kind: 'override'; item: QueueItem }
  | { kind: 'falseAlarm'; alert: Alert }
  | { kind: 'undo'; noShow: NoShow }

export function Desk() {
  const { t } = useTranslation()
  const { api, guard } = useAuth()
  const queryClient = useQueryClient()
  const [action, setAction] = useState<Action | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const queue = useQuery({
    queryKey: ['staff', 'queue'],
    queryFn: () => guard(() => api!.queue()),
    enabled: api !== null,
    refetchInterval: POLL_MS,
    refetchIntervalInBackground: true,
  })
  const accept = useMutation({
    mutationFn: (item: QueueItem) => guard(() => api!.decide(item.session_id, { action: 'accept' })),
    onSuccess: (_r, item) => {
      setSaved(`${t('desk.saved')} ${t('desk.token', { token: item.token_no ?? '' })}`)
      void queryClient.invalidateQueries({ queryKey: ['staff', 'queue'] })
    },
  })
  const alertStep = useMutation({
    mutationFn: ({ alert, step }: { alert: Alert; step: 'acknowledge' | 'resolve' }) =>
      guard(() => (step === 'acknowledge' ? api!.acknowledge(alert.event_id) : api!.resolve(alert.event_id))),
    onSuccess: (_r, { step }) => {
      setSaved(step === 'acknowledge' ? t('desk.acknowledged') : t('desk.resolved'))
      void queryClient.invalidateQueries({ queryKey: ['staff', 'queue'] })
    },
  })
  const data = queue.data
  const updated = queue.dataUpdatedAt ? timeIST(new Date(queue.dataUpdatedAt).toISOString()) : ''

  return (
    <>
      <PageTitle sub={updated ? t('desk.polling', { time: updated }) : t('staff.loading')}>
        {t('desk.title')}
      </PageTitle>
      {queue.error ? <ErrorBanner message={errorText(queue.error, t('error.network'))} /> : null}
      {accept.error ? <ErrorBanner message={errorText(accept.error, t('error.generic'))} /> : null}
      {alertStep.error ? <ErrorBanner message={errorText(alertStep.error, t('error.generic'))} /> : null}
      {saved ? <Notice>{saved}</Notice> : null}
      {data ? (
        <div className="flex flex-col gap-8">
          <Alerts
            alerts={data.alerts}
            busy={alertStep.isPending}
            onStep={(alert, step) => alertStep.mutate({ alert, step })}
            onFalseAlarm={(alert) => setAction({ kind: 'falseAlarm', alert })}
          />
          <Queue
            items={data.items}
            busy={accept.isPending}
            onAccept={(item) => accept.mutate(item)}
            onOverride={(item) => setAction({ kind: 'override', item })}
          />
          <NoShows items={data.no_shows} onUndo={(noShow) => setAction({ kind: 'undo', noShow })} />
        </div>
      ) : null}
      {action ? (
        <ActionDialog
          action={action}
          clinics={data?.targets ?? []}
          onClose={() => setAction(null)}
          onDone={(message) => {
            setAction(null)
            setSaved(message)
            void queryClient.invalidateQueries({ queryKey: ['staff', 'queue'] })
          }}
        />
      ) : null}
    </>
  )
}

function errorText(error: unknown, fallback: string): string {
  return error instanceof ApiError && error.detail ? error.detail : fallback
}

/** Re-renders every `ms` so elapsed times keep running. */
function useNow(ms: number): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms)
    return () => window.clearInterval(id)
  }, [ms])
  return now
}

/** How long since the alert: a running mm:ss clock while an emergency waits for staff, else
 * whole minutes. */
function Elapsed({ since, running }: { since: string; running: boolean }) {
  const { t } = useTranslation()
  const now = useNow(running ? 1_000 : 15_000)
  const seconds = Math.max(0, Math.floor((now - new Date(since).getTime()) / 1000))
  if (running) {
    const mm = String(Math.floor(seconds / 60)).padStart(2, '0')
    const ss = String(seconds % 60).padStart(2, '0')
    return (
      <span className="text-lead font-bold text-danger tabular-nums">
        {t('desk.waitingFor', { time: `${mm}:${ss}` })}
      </span>
    )
  }
  const minutes = Math.floor(seconds / 60)
  return <span>{minutes < 1 ? t('desk.justNow') : t('desk.minutesAgo', { count: minutes })}</span>
}

/** How long the oldest open alert has been open, in whole minutes (updates every 15 s). */
function OldestAlert({ alerts }: { alerts: Alert[] }) {
  const { t } = useTranslation()
  const now = useNow(15_000)
  const oldest = Math.min(...alerts.map((a) => new Date(a.alerted_at).getTime()))
  const minutes = Math.max(0, Math.floor((now - oldest) / 60_000))
  return (
    <p className="flex items-center gap-2 rounded-kiosk border-2 border-danger bg-danger-soft px-3 py-1 text-body font-bold text-danger">
      <Clock aria-hidden className="size-5 shrink-0" />
      {t('desk.oldestAlert', { minutes })}
    </p>
  )
}

function Alerts({
  alerts,
  busy,
  onStep,
  onFalseAlarm,
}: {
  alerts: Alert[]
  busy: boolean
  onStep: (a: Alert, step: 'acknowledge' | 'resolve') => void
  onFalseAlarm: (a: Alert) => void
}) {
  const { t } = useTranslation()
  return (
    <section aria-labelledby="alerts-title">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-3">
        <h2 id="alerts-title" className="text-lead font-bold">
          {t('desk.alertsTitle')} ({alerts.length})
        </h2>
        {alerts.length ? <OldestAlert alerts={alerts} /> : null}
      </div>
      {alerts.length === 0 ? (
        <p className="text-body text-ink-muted">{t('desk.noAlerts')}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {alerts.map((a) => {
            const emergency = a.level === 'emergency'
            const waiting = !a.acknowledged_at
            return (
              <li
                key={a.event_id}
                className={cn(
                  'flex flex-wrap items-center gap-4 rounded-kiosk border-2 border-l-8 px-4 py-3',
                  emergency ? 'border-danger bg-danger-soft' : 'border-notice-ink/50 bg-notice-soft',
                )}
              >
                <TriangleAlert
                  aria-hidden
                  className={cn('size-7 shrink-0', emergency ? 'text-danger' : 'text-notice-ink')}
                />
                <div className="min-w-0 flex-1">
                  <p className="text-body font-bold">
                    <Badge tone={emergency ? 'danger' : 'notice'}>
                      {emergency ? t('desk.emergency') : t('desk.urgent')}
                    </Badge>{' '}
                    {a.label}
                  </p>
                  <p className="text-body">
                    <PatientLine patient={a.patient} />
                    {a.patient ? ' · ' : ''}
                    {a.token_no
                      ? t('desk.token', { token: a.token_no })
                      : emergency
                        ? t('desk.emergencyNoBooking')
                        : t('desk.atKiosk')}
                  </p>
                  <p className="text-base text-ink">
                    {a.kiosk_location ? t('desk.where', { place: a.kiosk_location }) : t('desk.whereUnknown')}
                  </p>
                  {a.acknowledged_at ? (
                    <p className="text-base font-semibold text-ink">
                      {t('desk.acknowledgedBy', { who: a.acknowledged_by ?? '', time: timeIST(a.acknowledged_at) })}
                    </p>
                  ) : null}
                </div>
                <div className="flex flex-col items-end gap-2">
                  <Elapsed since={a.alerted_at} running={emergency && waiting} />
                  <div className="flex flex-wrap justify-end gap-2">
                    {waiting ? (
                      <Button size="md" disabled={busy} onClick={() => onStep(a, 'acknowledge')}>
                        {t('desk.acknowledge')}
                      </Button>
                    ) : (
                      <Button size="md" disabled={busy} onClick={() => onStep(a, 'resolve')}>
                        {t('desk.resolve')}
                      </Button>
                    )}
                    <Button variant="quiet" size="md" onClick={() => onFalseAlarm(a)}>
                      {t('desk.markFalseAlarm')}
                    </Button>
                  </div>
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function Queue({
  items,
  busy,
  onAccept,
  onOverride,
}: {
  items: QueueItem[]
  busy: boolean
  onAccept: (item: QueueItem) => void
  onOverride: (item: QueueItem) => void
}) {
  const { t } = useTranslation()
  const cols = t('desk.columns', { returnObjects: true })
  return (
    <section aria-labelledby="queue-title">
      <h2 id="queue-title" className="mb-3 text-lead font-bold">
        {t('desk.queueTitle')} ({items.length})
      </h2>
      {items.length === 0 ? (
        <p className="text-body text-ink-muted">{t('desk.noPatients')}</p>
      ) : (
        <div className="overflow-x-auto rounded-kiosk border-2 border-line bg-surface">
          <table className="w-full text-left text-base">
            <thead className="border-b-2 border-line bg-canvas">
              <tr>
                {[cols.token, cols.patient, cols.time, cols.suggested, cols.confidence, cols.flags, cols.decision].map(
                  (c) => (
                    <th key={c} scope="col" className="px-3 py-2 font-semibold">
                      {c}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <Row key={item.session_id} item={item} busy={busy} onAccept={onAccept} onOverride={onOverride} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function Row({
  item,
  busy,
  onAccept,
  onOverride,
}: {
  item: QueueItem
  busy: boolean
  onAccept: (item: QueueItem) => void
  onOverride: (item: QueueItem) => void
}) {
  const { t } = useTranslation()
  const emergency = item.status === 'emergency'
  const confidence =
    item.confidence !== null
      ? `${Math.round(item.confidence * 100)}%`
      : item.low_confidence
        ? t('desk.lowConfidence')
        : item.follow_up
          ? t('desk.followUp')
          : t('desk.notScored')
  // The "not sure on a danger sign" flag is already a plain review note below.
  const flags = item.flags.filter((f) => f.rule_id !== UNSURE_RULE || f.false_alarm)
  return (
    <tr className="border-b border-line align-top last:border-b-0">
      <th scope="row" className={cn('px-3 py-3 text-body font-bold', item.token_no ? 'whitespace-nowrap' : 'w-32')}>
        {item.token_no ?? (emergency ? t('desk.emergencyNoBooking') : t('desk.noToken'))}
      </th>
      <td className="min-w-52 px-3 py-3">
        <p>
          <PatientLine patient={item.patient} />
        </p>
        {item.complaint ? <p className="text-sm text-ink-muted">{item.complaint}</p> : null}
      </td>
      <td className="px-3 py-3 whitespace-nowrap">{timeIST(item.created_at)}</td>
      <td className="px-3 py-3">
        {emergency ? <Badge tone="danger">{t('desk.emergencyRow')}</Badge> : item.suggested_name}
      </td>
      <td className="px-3 py-3 whitespace-nowrap">
        {item.follow_up && item.confidence === null ? <Badge tone="neutral">{confidence}</Badge> : confidence}
      </td>
      <td className="px-3 py-3">
        <div className="flex max-w-xs flex-wrap gap-1">
          {flags.map((f) => (
            <Badge
              key={f.event_id}
              tone={f.false_alarm || f.resolved ? 'neutral' : f.level === 'emergency' ? 'danger' : 'notice'}
            >
              {f.false_alarm ? `${t('desk.falseAlarm')}: ${f.label}` : f.label}
            </Badge>
          ))}
          {item.needs_review ? <Badge tone="notice">{t('desk.needsReview')}</Badge> : null}
        </div>
        {item.review_notes.length ? (
          <ul className="mt-1 max-w-xs text-sm text-ink">
            {item.review_notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        ) : null}
      </td>
      <td className="px-3 py-3">
        {item.decision === 'accepted' ? (
          <p>
            <Badge tone="success">{t('desk.acceptedBy', { who: item.decided_by ?? '' })}</Badge>
          </p>
        ) : item.decision === 'overridden' ? (
          <div>
            <Badge tone="notice">{t('desk.changedTo', { clinic: item.final_name ?? '' })}</Badge>
            {item.override_reason ? <p className="mt-1 text-sm text-ink-muted">{item.override_reason}</p> : null}
          </div>
        ) : emergency ? null : (
          <div className="flex flex-wrap gap-2">
            <Button
              size="md"
              disabled={busy}
              onClick={() => onAccept(item)}
              aria-label={`${t('desk.accept')}: ${item.suggested_name ?? ''}, ${t('desk.token', { token: item.token_no ?? '' })}`}
            >
              {t('desk.accept')}
            </Button>
            <Button
              size="md"
              variant="secondary"
              onClick={() => onOverride(item)}
              aria-label={`${t('desk.change')}, ${t('desk.token', { token: item.token_no ?? '' })}`}
            >
              {t('desk.change')}
            </Button>
          </div>
        )}
      </td>
    </tr>
  )
}

function NoShows({ items, onUndo }: { items: NoShow[]; onUndo: (n: NoShow) => void }) {
  const { t } = useTranslation()
  return (
    <section aria-labelledby="noshow-title">
      <h2 id="noshow-title" className="mb-3 text-lead font-bold">
        {t('desk.noShowsTitle')} ({items.length})
      </h2>
      {items.length === 0 ? (
        <p className="text-body text-ink-muted">{t('desk.noNoShows')}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {items.map((n) => (
            <li
              key={n.appointment_id}
              className="flex flex-wrap items-center gap-4 rounded-kiosk border-2 border-line bg-surface px-4 py-3"
            >
              <div className="min-w-0 flex-1">
                <p className="text-body font-semibold">
                  {n.patient_name}
                  {n.token_no ? ` · ${t('desk.token', { token: n.token_no })}` : ''}
                </p>
                <p className="text-base text-ink-muted">
                  {n.target_name} · {t('desk.slotAt', { time: timeIST(n.slot_start), doctor: n.practitioner_name })}
                </p>
              </div>
              <Button variant="secondary" size="md" onClick={() => onUndo(n)}>
                {t('desk.undoNoShow')}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function ActionDialog({
  action,
  clinics,
  onClose,
  onDone,
}: {
  action: Action
  clinics: Clinic[]
  onClose: () => void
  onDone: (message: string) => void
}) {
  const { t } = useTranslation()
  const { api, guard } = useAuth()
  const [reason, setReason] = useState('')
  const [clinic, setClinic] = useState<string | null>(null)
  const [problems, setProblems] = useState<{ reason?: string; clinic?: string }>({})
  const save = useMutation({
    mutationFn: async () => {
      const why = reason.trim()
      if (action.kind === 'override')
        await guard(() => api!.decide(action.item.session_id, { action: 'override', target: clinic!, reason: why }))
      else if (action.kind === 'falseAlarm') await guard(() => api!.falseAlarm(action.alert.event_id, why))
      else await guard(() => api!.undoNoShow(action.noShow.appointment_id, why))
    },
    onSuccess: () => onDone(t('desk.saved')),
  })

  const submit = () => {
    const found = {
      reason: reason.trim().length >= MIN_REASON ? undefined : t('staff.reasonNeeded'),
      clinic:
        action.kind === 'override' && (!clinic || clinic === action.item.suggested_target)
          ? t('desk.clinicNeeded')
          : undefined,
    }
    setProblems(found)
    if (!found.reason && !found.clinic) save.mutate()
  }

  const title =
    action.kind === 'override'
      ? t('desk.changeTitle', { token: action.item.token_no ?? '' })
      : action.kind === 'falseAlarm'
        ? t('desk.falseAlarmTitle')
        : t('desk.undoTitle', { name: action.noShow.patient_name })
  const description =
    action.kind === 'override'
      ? t('desk.changeBody', { clinic: action.item.suggested_name ?? '' })
      : action.kind === 'falseAlarm'
        ? t('desk.falseAlarmBody')
        : t('desk.undoBody')

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={title}
      description={description}
      className="max-h-[92dvh] w-[min(94vw,46rem)] overflow-y-auto"
    >
      {save.error ? <ErrorBanner message={errorText(save.error, t('error.generic'))} /> : null}
      {action.kind === 'override' ? (
        <RadioCards
          label={t('desk.chooseClinic')}
          options={clinics.map((c) => ({ value: c.code, label: c.name }))}
          value={clinic}
          disabled={action.item.suggested_target ? [action.item.suggested_target] : []}
          onChange={(v) => {
            setClinic(v)
            setProblems((p) => ({ ...p, clinic: undefined }))
          }}
          error={problems.clinic}
        />
      ) : null}
      <ReasonField
        label={t('staff.reason')}
        hint={t('staff.reasonHint')}
        value={reason}
        onChange={(v) => {
          setReason(v)
          if (v.trim().length >= MIN_REASON) setProblems((p) => ({ ...p, reason: undefined }))
        }}
        error={problems.reason}
      />
      <div className="flex flex-wrap justify-end gap-3">
        <Button variant="quiet" size="md" onClick={onClose}>
          {t('staff.cancel')}
        </Button>
        <Button size="md" disabled={save.isPending} onClick={submit}>
          {save.isPending ? t('staff.saving') : t('staff.save')}
        </Button>
      </div>
    </Dialog>
  )
}
