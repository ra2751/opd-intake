import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Square, SquareCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ErrorBanner } from '@/kiosk/Shell'

import { useAuth } from './auth'
import { LoadState } from './board'
import { errorText, useBoard } from './boardData'
import { dateIST, timeIST } from './format'
import { Badge, PageTitle } from './ui'

/** "High-risk tomorrow" (T12 Part B, Section 5.3): appointments most likely to be missed, with
 * the top reasons and a suggested action. Shows which scorer is in use; when the trained model
 * failed its release gate, the simple rules are used and the page says so. */
export function NoShow() {
  const { t } = useTranslation()
  const { api, guard } = useAuth()
  const queryClient = useQueryClient()
  const list = useBoard('noshow', (api) => api.highRisk())
  const d = list.data
  // The "Done" tick: the patient was contacted. Audited by the API; never changes the
  // appointment or its risk score.
  // `shown` holds a tick the moment it is made, until the reloaded list carries the saved state.
  const [shown, setShown] = useState<Record<string, boolean>>({})
  const tick = useMutation({
    mutationFn: ({ id, done }: { id: string; done: boolean }) => guard(() => api!.contacted(id, done)),
    onSettled: async (_data, _error, { id }) => {
      await queryClient.invalidateQueries({ queryKey: ['board'] })
      setShown((now) => {
        const rest = { ...now }
        delete rest[id]
        return rest
      })
    },
  })
  return (
    <>
      <PageTitle sub={d ? t('noshow.intro', { date: dateIST(d.date) }) : undefined}>{t('noshow.title')}</PageTitle>
      {!d ? (
        <LoadState error={list.isError} />
      ) : (
        <>
          <div
            role="status"
            className="mb-4 flex flex-wrap items-center gap-3 rounded-kiosk border-2 border-notice-ink/40 bg-notice-soft px-4 py-3 text-body text-notice-ink"
          >
            <Badge tone={d.scorer.method === 'rules' ? 'notice' : 'success'}>
              {d.scorer.method === 'rules' ? t('noshow.rulesInUse') : t('noshow.modelInUse', { version: d.scorer.version })}
            </Badge>
            {d.scorer.message ? <span className="font-semibold">{d.scorer.message}</span> : null}
          </div>
          <p className="mb-1 text-body">
            {t('noshow.booked', { count: d.booked, high: d.high_risk.length })}{' '}
            {d.unscored > 0 ? t('noshow.unscored', { count: d.unscored }) : null}
          </p>
          <p className="mb-1 text-base text-ink-muted">{d.note}</p>
          {d.high_risk.length ? (
            <p className="mb-4 text-body font-semibold" role="status">
              {t('noshow.contactedCount', { done: d.contacted, total: d.high_risk.length })}
            </p>
          ) : null}
          {tick.error ? <ErrorBanner message={errorText(tick.error, t('error.generic'))} /> : null}
          {d.high_risk.length === 0 ? (
            <p className="text-body">{t('noshow.empty')}</p>
          ) : (
            <div className="overflow-x-auto rounded-kiosk border-2 border-line bg-surface">
              <table className="w-full text-left text-base">
                <caption className="sr-only">{t('noshow.title')}</caption>
                <thead>
                  <tr className="border-b-2 border-line">
                    <th scope="col" className="p-3">{t('noshow.time')}</th>
                    <th scope="col" className="p-3">{t('noshow.patient')}</th>
                    <th scope="col" className="p-3">{t('noshow.clinic')}</th>
                    <th scope="col" className="p-3">{t('noshow.risk')}</th>
                    <th scope="col" className="p-3">{t('noshow.reasons')}</th>
                    <th scope="col" className="p-3">{t('noshow.action')}</th>
                    <th scope="col" className="p-3">{t('noshow.done')}</th>
                  </tr>
                </thead>
                <tbody>
                  {d.high_risk.map((a) => (
                    <tr key={a.appointment_id} className="border-b border-line align-top">
                      <td className="p-3 whitespace-nowrap">{timeIST(a.slot_start)}</td>
                      <td className="p-3 font-semibold">{a.patient_name}</td>
                      <td className="p-3">
                        {a.target_name}
                        <span className="block text-sm text-ink-muted">{a.practitioner}</span>
                      </td>
                      <td className="p-3">{a.risk.toFixed(2)}</td>
                      <td className="p-3">
                        <ul className="list-disc pl-5">
                          {a.reasons.map((r) => (
                            <li key={r}>{r}</li>
                          ))}
                        </ul>
                      </td>
                      <td className="p-3">{a.suggestion}</td>
                      <td className="p-3">
                        <DoneTick
                          label={t('noshow.doneLabel', { patient: a.patient_name })}
                          text={t('noshow.done')}
                          checked={shown[a.appointment_id] ?? a.contacted !== null}
                          onChange={(done) => {
                            setShown((now) => ({ ...now, [a.appointment_id]: done }))
                            tick.mutate({ id: a.appointment_id, done })
                          }}
                        />
                        {a.contacted ? (
                          <span className="block text-sm text-ink-muted">
                            {t('noshow.contactedBy', { by: a.contacted.by, time: timeIST(a.contacted.at) })}
                          </span>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  )
}

/** A 48 px tick box (the staff touch-target rule), always with the word "Done", never an icon alone. */
function DoneTick({
  label,
  text,
  checked,
  onChange,
}: {
  label: string
  text: string
  checked: boolean
  onChange: (done: boolean) => void
}) {
  const Icon = checked ? SquareCheck : Square
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={
        'inline-flex min-h-12 min-w-12 items-center gap-2 rounded-kiosk border-2 px-3 text-base font-semibold ' +
        (checked ? 'border-success bg-success-soft text-success' : 'border-line-strong bg-surface text-ink')
      }
    >
      <Icon aria-hidden className="size-6 shrink-0" />
      {text}
    </button>
  )
}
