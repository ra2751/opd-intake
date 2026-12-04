import { LogOut } from 'lucide-react'
import { useEffect, useId, useRef, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { Label, Textarea } from '@/components/ui/fields'
import { cn } from '@/lib/utils'

import type { PatientInfo } from './api'
import { useAuth } from './auth'
import { PAGES, pagesFor, type Page } from './guard'
import { navigate } from './router'

// Shared pieces of the staff pages. Same tokens as the kiosk, denser for a laptop: base text
// 16-20 px, controls at least 48 px tall.

export function StaffShell({ page, children }: { page: Page | null; children: ReactNode }) {
  const { t } = useTranslation()
  const { user, signOut } = useAuth()
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="border-b-2 border-line bg-surface">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-2">
          <div className="flex items-center gap-8">
            <p className="text-lead font-bold text-primary">{t('staff.brand')}</p>
            {user ? (
              <nav aria-label={t('staff.nav')}>
                <ul className="flex gap-2">
                  {pagesFor(user.role).map((p) => (
                    <li key={p}>
                      <a
                        href={PAGES[p].path}
                        aria-current={p === page ? 'page' : undefined}
                        onClick={(e) => {
                          e.preventDefault()
                          navigate(PAGES[p].path)
                        }}
                        className={cn(
                          'inline-flex min-h-12 items-center rounded-kiosk px-4 text-body font-semibold',
                          p === page
                            ? 'bg-primary-soft text-primary-strong underline underline-offset-4'
                            : 'text-primary hover:bg-primary-soft',
                        )}
                      >
                        {t(`staff.pages.${p}`)}
                      </a>
                    </li>
                  ))}
                </ul>
              </nav>
            ) : null}
          </div>
          {user ? (
            <div className="flex items-center gap-4">
              <p className="text-base text-ink-muted">
                {t('staff.signedInAs', {
                  who: `${user.email ?? user.id} (${t(`staff.roles.${user.role}`)})`,
                })}
              </p>
              <Button variant="quiet" size="md" onClick={() => signOut()}>
                <LogOut aria-hidden className="size-5" />
                {t('staff.signOut')}
              </Button>
            </div>
          ) : null}
        </div>
      </header>
      <main className="mx-auto flex w-full max-w-7xl flex-1 flex-col px-6 py-6">{children}</main>
    </div>
  )
}

/** Page heading, focused on arrival so screen readers announce the page. */
export function PageTitle({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  const ref = useRef<HTMLHeadingElement>(null)
  useEffect(() => ref.current?.focus(), [])
  return (
    <div className="mb-6">
      <h1 ref={ref} tabIndex={-1} className="text-title font-bold outline-none">
        {children}
      </h1>
      {sub ? <p className="mt-1 text-base text-ink-muted">{sub}</p> : null}
    </div>
  )
}

export function Badge({
  tone,
  children,
}: {
  tone: 'danger' | 'notice' | 'neutral' | 'success'
  children: ReactNode
}) {
  const tones = {
    danger: 'border-danger bg-danger-soft text-danger-strong',
    notice: 'border-notice-ink/40 bg-notice-soft text-notice-ink',
    neutral: 'border-line-strong bg-canvas text-ink',
    success: 'border-success/50 bg-success-soft text-success',
  }
  return (
    <span
      className={cn(
        'inline-flex items-center rounded-md border px-2 py-0.5 text-sm font-semibold',
        tones[tone],
      )}
    >
      {children}
    </span>
  )
}

/** A required reason (staff actions) or optional note (doctor), with counter and name hint. */
export function ReasonField({
  label,
  hint,
  value,
  onChange,
  error,
  max = 300,
}: {
  label: string
  hint: string
  value: string
  onChange: (value: string) => void
  error?: string | null
  max?: number
}) {
  const { t } = useTranslation()
  const id = useId()
  return (
    <div>
      <Label htmlFor={id} className="text-body">
        {label}
      </Label>
      <p id={`${id}-hint`} className="mt-1 mb-2 text-base font-semibold text-notice-ink">
        {hint}
      </p>
      <Textarea
        id={id}
        value={value}
        maxLength={max}
        onChange={(e) => onChange(e.target.value)}
        className="min-h-28 text-body"
        aria-invalid={error ? true : undefined}
        aria-describedby={`${id}-hint ${id}-count${error ? ` ${id}-err` : ''}`}
      />
      <p id={`${id}-count`} className="mt-1 text-right text-sm text-ink-muted">
        {t('staff.counter', { count: value.length, max })}
      </p>
      {error ? (
        <p id={`${id}-err`} className="text-base font-semibold text-danger">
          {error}
        </p>
      ) : null}
    </div>
  )
}

/** One-tap choice from a short list, as a labelled radio group of buttons. */
export function RadioCards<T extends string>({
  label,
  options,
  value,
  onChange,
  disabled = [],
  error,
  columns = 2,
}: {
  label: string
  options: { value: T; label: string }[]
  value: T | null
  onChange: (value: T) => void
  disabled?: T[]
  error?: string | null
  columns?: 1 | 2
}) {
  const id = useId()
  return (
    <div>
      <p id={id} className="mb-2 text-body font-semibold">
        {label}
      </p>
      <div
        role="radiogroup"
        aria-labelledby={id}
        aria-describedby={error ? `${id}-err` : undefined}
        className={cn('grid gap-2', columns === 2 && 'sm:grid-cols-2')}
      >
        {options.map((o) => (
          <Button
            key={o.value}
            role="radio"
            aria-checked={value === o.value}
            variant={value === o.value ? 'primary' : 'secondary'}
            size="md"
            disabled={disabled.includes(o.value)}
            onClick={() => onChange(o.value)}
            className="justify-start text-left"
          >
            {o.label}
          </Button>
        ))}
      </div>
      {error ? (
        <p id={`${id}-err`} className="mt-1 text-base font-semibold text-danger">
          {error}
        </p>
      ) : null}
    </div>
  )
}

/** A short status line after an action, read out by screen readers. */
export function Notice({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="mb-4 rounded-kiosk border-2 border-success/50 bg-success-soft px-4 py-3 text-body text-success">
      {children}
    </p>
  )
}

/** Name, then age and sex, e.g. "Gopal Reddy · 64 · Male". */
export function PatientLine({ patient }: { patient: PatientInfo | null }) {
  const { t } = useTranslation()
  if (!patient) return null
  const sex: string = patient.sex ? t(`staff.sex.${patient.sex}` as const) : ''
  const details: string =
    patient.age !== null && sex ? t('staff.ageSex', { age: patient.age, sex }) : String(patient.age ?? sex)
  return (
    <>
      <span className="font-bold">{patient.name}</span>
      {details !== '' ? <span className="text-ink"> · {details}</span> : null}
    </>
  )
}
