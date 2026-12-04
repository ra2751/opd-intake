import { CircleHelp, LoaderCircle, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

/** The frame of every screen: name, "Need help? Ask staff", the screen, and the busy state. */
export function Shell({
  children,
  busy,
  tone = 'normal',
}: {
  children: ReactNode
  busy: boolean
  tone?: 'normal' | 'danger'
}) {
  const { t } = useTranslation()
  const [help, setHelp] = useState(false)
  const danger = tone === 'danger'
  return (
    <div className={cn('flex min-h-dvh flex-col', danger ? 'on-danger bg-danger text-white' : '')}>
      <header
        className={cn(
          'flex items-center justify-between gap-4 border-b-2 px-6 py-3',
          danger ? 'border-white/40' : 'border-line bg-surface',
        )}
      >
        <p className={cn('text-lead font-bold', danger ? 'text-white' : 'text-primary')}>
          {t('app.name')}
        </p>
        <Button
          variant={danger ? 'onDanger' : 'secondary'}
          size="md"
          onClick={() => setHelp(true)}
          className="min-h-14"
        >
          <CircleHelp aria-hidden className="size-7" />
          {t('app.help')}
        </Button>
      </header>
      <main className="relative mx-auto flex w-full max-w-3xl flex-1 flex-col px-6 py-8">
        <div aria-busy={busy} className={cn('flex flex-1 flex-col', busy && 'pointer-events-none')}>
          {children}
        </div>
        {busy ? <Busy /> : null}
      </main>
      <Dialog open={help} onOpenChange={setHelp} title={t('app.helpTitle')} description={t('app.helpBody')}>
        <Button onClick={() => setHelp(false)}>{t('app.close')}</Button>
      </Dialog>
    </div>
  )
}

function Busy() {
  const { t } = useTranslation()
  return (
    <div className="absolute inset-0 flex items-center justify-center bg-canvas/80">
      <div
        role="status"
        aria-live="polite"
        className="mx-6 flex max-w-xl items-center gap-5 rounded-kiosk border-2 border-line bg-surface p-8 shadow-lg"
      >
        <LoaderCircle aria-hidden className="size-12 shrink-0 animate-spin-slow text-primary" />
        <p className="text-lead text-ink">{t('app.working')}</p>
      </div>
    </div>
  )
}

/** Screen heading. Focused on arrival so screen readers announce each new screen. */
export function Title({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  const ref = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    ref.current?.focus()
  }, [])
  return (
    <div className="mb-8">
      <h1 ref={ref} tabIndex={-1} className="text-display font-bold outline-none">
        {children}
      </h1>
      {sub ? <p className="mt-3 text-lead text-ink-muted">{sub}</p> : null}
    </div>
  )
}

/** A friendly error with a way forward: try again, or ask staff. Never a dead end. */
export function ErrorBanner({ message, onRetry }: { message: string; onRetry?: () => void }) {
  const { t } = useTranslation()
  return (
    <div
      role="alert"
      className="mb-6 flex flex-col gap-4 rounded-kiosk border-2 border-danger bg-danger-soft p-5 text-ink"
    >
      <p className="flex items-start gap-3 text-lead">
        <TriangleAlert aria-hidden className="mt-1 size-7 shrink-0 text-danger" />
        {message}
      </p>
      {onRetry ? (
        <Button variant="secondary" size="md" onClick={onRetry} className="self-start">
          {t('error.retry')}
        </Button>
      ) : null}
    </div>
  )
}

/** Big stacked choices (one tap answers). Used for options and yes/no. */
export function ChoiceList({
  options,
  onChoose,
  label,
}: {
  options: readonly string[]
  onChoose: (option: string) => void
  label: string
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-col gap-4">
      {options.map((option) => (
        <Button
          key={option}
          variant="secondary"
          className="w-full justify-start text-left"
          onClick={() => onChoose(option)}
        >
          {option}
        </Button>
      ))}
    </div>
  )
}
