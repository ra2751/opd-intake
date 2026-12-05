import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { ErrorBanner } from '@/kiosk/Shell'

import type { AuditChange } from './api'
import { useAuth } from './auth'
import { LoadState, Section } from './board'
import { errorText, useBoard, useWho } from './boardData'
import { dateTimeIST } from './format'
import { Badge, Notice, PageTitle, ReasonField } from './ui'

const MIN_REASON = 3

type Change = { kind: 'kill'; on: boolean } | { kind: 'model'; model: string }

/** Admin settings (T12 Part B): kill switch and model switch. Each change needs a reason and is
 * written to the audit log by the API; the page shows who changed it last and when. */
export function Settings() {
  const { t } = useTranslation()
  const settings = useBoard('settings', (api) => api.adminSettings(), 15_000)
  const [change, setChange] = useState<Change | null>(null)
  const [saved, setSaved] = useState(false)
  const s = settings.data
  return (
    <>
      <PageTitle sub={t('settings.intro')}>{t('settings.title')}</PageTitle>
      {saved ? <Notice>{t('settings.saved')}</Notice> : null}
      {!s ? (
        <LoadState error={settings.isError} />
      ) : (
        <>
          <Section title={t('settings.killTitle')}>
            <article className="flex flex-col gap-3 rounded-kiosk border-2 border-line bg-surface p-4">
              <p className="text-base text-ink-muted">{t('settings.killHelp')}</p>
              <p className="flex flex-wrap items-center gap-2 text-body font-semibold" role="status">
                {s.kill_switch ? <Badge tone="danger">{t('governance.killOn')}</Badge> : null}
                {s.kill_switch ? t('settings.killStateOn') : t('settings.killStateOff')}
              </p>
              <LastChange change={s.last_changes.kill_switch} />
              <Button
                size="md"
                variant={s.kill_switch ? 'secondary' : 'danger'}
                className="self-start"
                onClick={() => {
                  setSaved(false)
                  setChange({ kind: 'kill', on: !s.kill_switch })
                }}
              >
                {s.kill_switch ? t('settings.turnOff') : t('settings.turnOn')}
              </Button>
            </article>
          </Section>
          <Section title={t('settings.modelTitle')}>
            <article className="flex flex-col gap-3 rounded-kiosk border-2 border-line bg-surface p-4">
              <p className="text-base text-ink-muted">{t('settings.modelHelp')}</p>
              <p className="text-body font-semibold" role="status">
                {t('settings.modelFirst', { model: s.active_model })}
              </p>
              <LastChange change={s.last_changes.model_switch} />
              <ul className="flex flex-col gap-2">
                {s.models.map((m) => (
                  <li key={m.model} className="flex flex-wrap items-center justify-between gap-3 border-b border-line py-2">
                    <span className="text-body">
                      <span className="font-semibold">{m.model}</span>
                      <span className="text-ink-muted"> · {m.role}</span>
                    </span>
                    {m.model === s.active_model ? (
                      <Badge tone="success">{t('settings.inUseFirst')}</Badge>
                    ) : (
                      <Button
                        size="md"
                        variant="secondary"
                        onClick={() => {
                          setSaved(false)
                          setChange({ kind: 'model', model: m.model })
                        }}
                      >
                        {t('settings.useModel', { model: m.model })}
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            </article>
          </Section>
        </>
      )}
      {change ? (
        <ChangeDialog
          change={change}
          onClose={() => setChange(null)}
          onSaved={() => {
            setChange(null)
            setSaved(true)
          }}
        />
      ) : null}
    </>
  )
}

function LastChange({ change }: { change: AuditChange | null }) {
  const { t } = useTranslation()
  const who = useWho()
  return (
    <p className="text-base text-ink-muted">
      {change ? t('settings.lastChange', { by: who(change), at: dateTimeIST(change.at) }) : t('settings.neverChanged')}
    </p>
  )
}

function ChangeDialog({ change, onClose, onSaved }: { change: Change; onClose: () => void; onSaved: () => void }) {
  const { t } = useTranslation()
  const { api, guard } = useAuth()
  const queryClient = useQueryClient()
  const [reason, setReason] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: () =>
      guard(() =>
        change.kind === 'kill' ? api!.killSwitch(change.on, reason.trim()) : api!.switchModel(change.model, reason.trim()),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['board'] })
      onSaved()
    },
  })
  const title =
    change.kind === 'kill'
      ? change.on
        ? t('settings.confirmKillOn')
        : t('settings.confirmKillOff')
      : t('settings.confirmModel', { model: change.model })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={title} className="w-[min(94vw,40rem)]">
      {save.error ? <ErrorBanner message={errorText(save.error, t('error.generic'))} /> : null}
      <ReasonField
        label={t('settings.reasonLabel')}
        hint={t('staff.reasonHint')}
        value={reason}
        onChange={(v) => {
          setReason(v)
          if (v.trim().length >= MIN_REASON) setProblem(null)
        }}
        error={problem}
      />
      <div className="flex flex-wrap justify-end gap-3">
        <Button variant="quiet" size="md" onClick={onClose}>
          {t('staff.cancel')}
        </Button>
        <Button
          size="md"
          disabled={save.isPending}
          onClick={() => (reason.trim().length >= MIN_REASON ? save.mutate() : setProblem(t('staff.reasonNeeded')))}
        >
          {save.isPending ? t('staff.saving') : t('staff.save')}
        </Button>
      </div>
    </Dialog>
  )
}
