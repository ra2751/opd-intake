import { useTranslation } from 'react-i18next'

import { LoadState } from './board'
import { useBoard } from './boardData'
import { dateIST, timeIST } from './format'
import { Badge, PageTitle } from './ui'

/** "High-risk tomorrow" (T12 Part B, Section 5.3): appointments most likely to be missed, with
 * the top reasons and a suggested action. Shows which scorer is in use; when the trained model
 * failed its release gate, the simple rules are used and the page says so. */
export function NoShow() {
  const { t } = useTranslation()
  const list = useBoard('noshow', (api) => api.highRisk())
  const d = list.data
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
          <p className="mb-4 text-base text-ink-muted">{d.note}</p>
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
