import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ThumbsDown, ThumbsUp } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { ErrorBanner } from '@/kiosk/Shell'

import type { DoctorCard, NextPatient, ReasonCode } from './api'
import { useAuth } from './auth'
import { dateIST, timeIST } from './format'
import { Badge, Notice, PageTitle, PatientLine, RadioCards, ReasonField } from './ui'

const POLL_MS = 15_000

export function Doctor() {
  const { t } = useTranslation()
  const { api, guard } = useAuth()
  const queryClient = useQueryClient()
  const next = useQuery({
    queryKey: ['doctor', 'next'],
    queryFn: () => guard(() => api!.nextPatient()),
    enabled: api !== null,
    refetchInterval: POLL_MS,
  })
  const step = useMutation({
    mutationFn: ({ id, kind }: { id: string; kind: 'callIn' | 'seen' }) =>
      guard(() => (kind === 'callIn' ? api!.callIn(id) : api!.seen(id))),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['doctor', 'next'] }),
  })
  const data = next.data
  const patient = data?.patient ?? null
  return (
    <>
      <PageTitle
        sub={data ? t('doctor.waiting', { count: data.waiting, clinic: data.clinic_name }) : t('staff.loading')}
      >
        {t('doctor.title')}
      </PageTitle>
      {next.error ? <ErrorBanner message={errorText(next.error, t('error.network'))} /> : null}
      {step.error ? <ErrorBanner message={errorText(step.error, t('error.generic'))} /> : null}
      {data && !patient ? <p className="text-body text-ink-muted">{t('doctor.empty')}</p> : null}
      {data && patient ? (
        <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
          <Card patient={patient} />
          <section
            aria-labelledby="visit-title"
            className="flex flex-col gap-4 self-start rounded-kiosk border-2 border-line bg-surface p-6"
          >
            <h2 id="visit-title" className="text-lead font-bold">
              {patient.status === 'called_in'
                ? t('doctor.inRoom', { time: timeIST(patient.called_in_at) })
                : t('doctor.callInHelp', { token: patient.token_no ?? '' })}
            </h2>
            {patient.status === 'waiting' ? (
              <Button
                size="md"
                disabled={step.isPending}
                onClick={() => step.mutate({ id: patient.session_id, kind: 'callIn' })}
              >
                {t('doctor.callIn')}
              </Button>
            ) : (
              <>
                <Button
                  size="md"
                  disabled={step.isPending}
                  onClick={() => step.mutate({ id: patient.session_id, kind: 'seen' })}
                >
                  {t('doctor.seen')}
                </Button>
                <FeedbackForm key={patient.session_id} data={data} patient={patient} />
              </>
            )}
          </section>
        </div>
      ) : null}
    </>
  )
}

function errorText(error: unknown, fallback: string): string {
  return error instanceof ApiError && error.detail ? error.detail : fallback
}

function Card({ patient }: { patient: DoctorCard }) {
  const { t } = useTranslation()
  return (
    <article aria-labelledby="card-title" className="self-start rounded-kiosk border-2 border-line bg-surface p-6">
      <h2 id="card-title" className="sr-only">
        {t('doctor.cardTitle')}
      </h2>
      <div className="flex flex-wrap items-baseline justify-between gap-3 border-b-2 border-line pb-4">
        <p className="text-title">
          <PatientLine patient={patient.patient} />
        </p>
        <p className="text-body">
          <span className="text-ink-muted">{t('doctor.token')} </span>
          <strong className="text-title text-primary">{patient.token_no ?? ''}</strong>
        </p>
      </div>
      {patient.follow_up || patient.low_confidence ? (
        <ul className="mt-3 flex flex-wrap gap-2" aria-label={t('doctor.cardTitle')}>
          {patient.follow_up ? (
            <li>
              <Badge tone="neutral">
                {t('doctor.followUp')}
                {patient.last_visit
                  ? ` · ${t('doctor.lastVisit', {
                      date: dateIST(patient.last_visit.date),
                      clinic: patient.last_visit.clinic_name,
                    })}`
                  : ''}
              </Badge>
            </li>
          ) : null}
          {patient.low_confidence ? (
            <li>
              <Badge tone="notice">{t('doctor.staffReview')}</Badge>
            </li>
          ) : null}
        </ul>
      ) : null}
      <dl className="mt-4 grid grid-cols-3 gap-4 border-b-2 border-line pb-4">
        <div>
          <dt className="text-base text-ink-muted">{t('doctor.time')}</dt>
          <dd className="text-body font-semibold">
            {patient.slot_start ? t('doctor.appointmentAt', { time: timeIST(patient.slot_start) }) : t('doctor.noAppointment')}
          </dd>
        </div>
        <div>
          <dt className="text-base text-ink-muted">{t('doctor.clinic')}</dt>
          <dd className="text-body font-semibold">{patient.clinic_name}</dd>
        </div>
        <div>
          <dt className="text-base text-ink-muted">{t('doctor.confidence')}</dt>
          <dd className="text-body font-semibold">
            {patient.confidence !== null
              ? `${Math.round(patient.confidence * 100)}%`
              : patient.low_confidence
                ? t('doctor.belowBar')
                : t('doctor.notUsed')}
          </dd>
        </div>
      </dl>
      <dl className="mt-4 flex flex-col gap-4 text-body">
        <div>
          <dt className="text-base font-semibold text-ink-muted">{t('doctor.complaint')}</dt>
          <dd className="text-lead">{patient.chief_complaint}</dd>
        </div>
        <div>
          <dt className="text-base font-semibold text-ink-muted">{t('doctor.duration')}</dt>
          <dd>{patient.duration ?? t('doctor.notGiven')}</dd>
        </div>
        <div>
          <dt className="text-base font-semibold text-ink-muted">{t('doctor.dangerSigns')}</dt>
          <dd>
            {patient.danger_signs_ticked.length ? (
              <ul className="mt-1 flex flex-wrap gap-2">
                {patient.danger_signs_ticked.map((s) => (
                  <li key={s}>
                    <Badge tone="notice">{s}</Badge>
                  </li>
                ))}
              </ul>
            ) : (
              t('doctor.noDangerSigns')
            )}
          </dd>
        </div>
        {patient.answers.length ? (
          <div>
            <dt className="text-base font-semibold text-ink-muted">{t('doctor.answers')}</dt>
            <dd>
              <ol className="mt-1 flex flex-col gap-1">
                {patient.answers.map((a, i) => (
                  <li key={i} className="border-l-4 border-line pl-3">
                    {a.question} <strong>{a.answer}</strong>
                  </li>
                ))}
              </ol>
            </dd>
          </div>
        ) : null}
        <div>
          <dt className="text-base font-semibold text-ink-muted">{t('doctor.confirmedBy')}</dt>
          <dd>{patient.confirmed_by}</dd>
        </div>
      </dl>
    </article>
  )
}

function FeedbackForm({ data, patient }: { data: NextPatient; patient: DoctorCard }) {
  const { t } = useTranslation()
  const { api, guard } = useAuth()
  const queryClient = useQueryClient()
  const [verdict, setVerdict] = useState<'up' | 'down' | null>(null)
  const [reason, setReason] = useState<ReasonCode | null>(null)
  const [clinic, setClinic] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const [problems, setProblems] = useState<{ reason?: string; clinic?: string }>({})
  const save = useMutation({
    mutationFn: (thumbsUp: boolean) =>
      guard(() =>
        api!.feedback(
          patient.session_id,
          thumbsUp
            ? { thumbs_up: true }
            : {
                thumbs_up: false,
                reason_code: reason!,
                ...(reason === 'wrong_clinic' ? { correct_target: clinic! } : {}),
                ...(note.trim() ? { note: note.trim() } : {}),
              },
        ),
      ),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['doctor', 'next'] }),
  })
  if (save.isSuccess) return <Notice>{t('doctor.thanks')}</Notice>
  if (patient.feedback_given) return <p className="text-body text-ink-muted">{t('doctor.feedbackSaved')}</p>

  const submitDown = () => {
    const found = {
      reason: reason ? undefined : t('doctor.reasonNeeded'),
      clinic: reason === 'wrong_clinic' && !clinic ? t('doctor.clinicNeeded') : undefined,
    }
    setProblems(found)
    if (!found.reason && !found.clinic) save.mutate(false)
  }

  return (
    <div role="group" aria-labelledby="feedback-title" className="flex flex-col gap-4 border-t-2 border-line pt-4">
      <h3 id="feedback-title" className="text-lead font-bold">
        {t('doctor.rightClinic')}
      </h3>
      {save.error ? (
        <ErrorBanner
          message={save.error instanceof ApiError && save.error.detail ? save.error.detail : t('error.generic')}
        />
      ) : null}
      <div className="grid grid-cols-2 gap-3">
        <Button
          size="md"
          variant={verdict === 'up' ? 'primary' : 'secondary'}
          aria-pressed={verdict === 'up'}
          disabled={save.isPending}
          onClick={() => {
            setVerdict('up')
            save.mutate(true)
          }}
        >
          <ThumbsUp aria-hidden className="size-6" />
          {t('doctor.yes')}
        </Button>
        <Button
          size="md"
          variant={verdict === 'down' ? 'primary' : 'secondary'}
          aria-pressed={verdict === 'down'}
          disabled={save.isPending}
          onClick={() => setVerdict('down')}
        >
          <ThumbsDown aria-hidden className="size-6" />
          {t('doctor.no')}
        </Button>
      </div>
      {verdict === 'down' ? (
        <>
          <RadioCards
            label={t('doctor.reasonTitle')}
            options={data.reasons.map((r) => ({ value: r.code, label: r.text }))}
            value={reason}
            columns={1}
            onChange={(v) => {
              setReason(v)
              setProblems({})
            }}
            error={problems.reason}
          />
          {reason === 'wrong_clinic' ? (
            <RadioCards
              label={t('doctor.whichClinic')}
              options={data.targets
                .filter((c) => c.code !== patient.clinic)
                .map((c) => ({ value: c.code, label: c.name }))}
              value={clinic}
              onChange={(v) => {
                setClinic(v)
                setProblems((p) => ({ ...p, clinic: undefined }))
              }}
              error={problems.clinic}
            />
          ) : null}
          <ReasonField label={t('doctor.note')} hint={t('doctor.noteHint')} value={note} onChange={setNote} />
          <Button size="md" variant="secondary" disabled={save.isPending} onClick={submitDown}>
            {save.isPending ? t('staff.saving') : t('doctor.submit')}
          </Button>
        </>
      ) : null}
    </div>
  )
}
