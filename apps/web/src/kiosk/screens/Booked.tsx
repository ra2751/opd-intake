import QRCode from 'qrcode'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { BookedStep } from '@/api/types'
import { Button } from '@/components/ui/button'

import { formatSlot } from '../logic'
import { Title } from '../Shell'

export function Booked({ step, onDone }: { step: BookedStep; onDone: () => void }) {
  const { t } = useTranslation()
  const [qr, setQr] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    QRCode.toDataURL(step.qr_payload, { margin: 1, width: 320, errorCorrectionLevel: 'M' })
      .then((url) => live && setQr(url))
      .catch(() => live && setQr(null))
    return () => {
      live = false
    }
  }, [step.qr_payload])

  return (
    <>
      <Title>{t('booked.title')}</Title>
      <div className="grid gap-6 sm:grid-cols-[1fr_auto]">
        <div className="rounded-kiosk border-2 border-primary bg-surface p-6">
          <p className="text-lead text-ink-muted">{t('booked.token')}</p>
          <p className="text-token font-bold tracking-wide text-primary">{step.token_no}</p>
          <dl className="mt-6 grid grid-cols-[auto_1fr] gap-x-6 gap-y-3 text-lead">
            <dt className="text-ink-muted">{t('booked.clinic')}</dt>
            <dd className="font-semibold">{step.routed_target_name}</dd>
            {step.slot ? (
              <>
                <dt className="text-ink-muted">{t('booked.doctor')}</dt>
                <dd className="font-semibold">{step.slot.practitioner_name}</dd>
                <dt className="text-ink-muted">{t('booked.time')}</dt>
                <dd className="font-semibold">{formatSlot(step.slot.start)}</dd>
              </>
            ) : (
              <dd className="col-span-2">{t('booked.noSlot')}</dd>
            )}
          </dl>
        </div>
        <figure className="flex flex-col items-center gap-3 rounded-kiosk border-2 border-line bg-surface p-4">
          {qr ? (
            <img src={qr} alt={t('booked.qr', { token: step.token_no })} className="size-56" />
          ) : (
            <div className="size-56" aria-hidden />
          )}
          <figcaption className="text-body text-ink-muted">{t('booked.qrCaption')}</figcaption>
        </figure>
      </div>
      <p className="mt-6 text-lead">{step.message}</p>
      <Button onClick={onDone} className="mt-auto w-full">
        {t('booked.done')}
      </Button>
    </>
  )
}
