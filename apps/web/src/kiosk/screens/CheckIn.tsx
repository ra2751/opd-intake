import { useId, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { normalisePhone } from '@/api/client'
import type { CheckInRequest } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Input, Label } from '@/components/ui/fields'
import { cn } from '@/lib/utils'

import { ErrorBanner, Title } from '../Shell'

type Mode = 'returning' | 'new'
type Sex = 'female' | 'male' | 'other'
type Field = 'name' | 'age' | 'sex' | 'phone'

interface Props {
  onSubmit: (request: CheckInRequest) => void
  onBack: () => void
  error: string | null
  onRetry?: () => void
}

export function CheckIn({ onSubmit, onBack, error, onRetry }: Props) {
  const { t } = useTranslation()
  const [mode, setMode] = useState<Mode>('returning')
  return (
    <>
      <Title>{t('checkin.title')}</Title>
      <div role="radiogroup" aria-label={t('checkin.title')} className="mb-8 grid gap-4 sm:grid-cols-2">
        {(['returning', 'new'] as const).map((m) => (
          <Button
            key={m}
            role="radio"
            aria-checked={mode === m}
            variant={mode === m ? 'primary' : 'secondary'}
            onClick={() => setMode(m)}
          >
            {t(m === 'returning' ? 'checkin.returning' : 'checkin.newPatient')}
          </Button>
        ))}
      </div>
      {error ? <ErrorBanner message={error} onRetry={onRetry} /> : null}
      {mode === 'returning' ? (
        <Returning onSubmit={onSubmit} />
      ) : (
        <NewPatient onSubmit={onSubmit} />
      )}
      <Button variant="quiet" size="md" onClick={onBack} className="mt-8 self-start">
        {t('app.back')}
      </Button>
    </>
  )
}

function FieldError({ id, message }: { id: string; message: string | null }) {
  return message ? (
    <p id={id} className="mt-2 text-body font-semibold text-danger">
      {message}
    </p>
  ) : null
}

function PhoneField({
  value,
  onChange,
  error,
}: {
  value: string
  onChange: (v: string) => void
  error: string | null
}) {
  const { t } = useTranslation()
  const id = useId()
  return (
    <div>
      <Label htmlFor={id}>{t('checkin.phone')}</Label>
      <p id={`${id}-hint`} className="mb-2 text-body text-ink-muted">
        {t('checkin.phoneHint')}
      </p>
      <div className="flex items-stretch gap-3">
        <span className="flex items-center rounded-kiosk border-2 border-line bg-canvas px-4 text-lead" aria-hidden>
          +91
        </span>
        <Input
          id={id}
          type="tel"
          inputMode="numeric"
          maxLength={14}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={`${id}-hint${error ? ` ${id}-err` : ''}`}
        />
      </div>
      <FieldError id={`${id}-err`} message={error} />
    </div>
  )
}

function Returning({ onSubmit }: { onSubmit: (r: CheckInRequest) => void }) {
  const { t } = useTranslation()
  const [phone, setPhone] = useState('')
  const [codeSent, setCodeSent] = useState(false)
  const [otp, setOtp] = useState('')
  const [errors, setErrors] = useState<{ phone?: string; otp?: string }>({})
  const otpId = useId()

  const sendCode = (e: FormEvent) => {
    e.preventDefault()
    if (!normalisePhone(phone)) return setErrors({ phone: t('checkin.phoneInvalid') })
    setErrors({})
    setCodeSent(true) // demo: the simulated OTP is always 123456
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    const normalised = normalisePhone(phone)
    if (!normalised) return setErrors({ phone: t('checkin.phoneInvalid') })
    if (!/^\d{6}$/.test(otp)) return setErrors({ otp: t('checkin.codeInvalid') })
    setErrors({})
    onSubmit({ kind: 'existing', phone: normalised, otp })
  }

  return (
    <form onSubmit={codeSent ? submit : sendCode} noValidate className="flex flex-col gap-6">
      <PhoneField
        value={phone}
        onChange={(v) => {
          setPhone(v)
          setErrors((e) => ({ ...e, phone: undefined }))
        }}
        error={errors.phone ?? null}
      />
      {codeSent ? (
        <div>
          <Label htmlFor={otpId}>{t('checkin.code')}</Label>
          <p id={`${otpId}-hint`} className="mb-2 text-body text-ink-muted">
            {t('checkin.codeHint')}
          </p>
          {/* Appears after "Send code": move focus here so typing goes into the code box. */}
          <Input
            id={otpId}
            autoFocus
            inputMode="numeric"
            maxLength={6}
            value={otp}
            onChange={(e) => {
              setOtp(e.target.value.replace(/\D/g, ''))
              setErrors((er) => ({ ...er, otp: undefined }))
            }}
            aria-invalid={errors.otp ? true : undefined}
            aria-describedby={`${otpId}-hint${errors.otp ? ` ${otpId}-err` : ''}`}
          />
          <FieldError id={`${otpId}-err`} message={errors.otp ?? null} />
        </div>
      ) : null}
      <Button type="submit" className="w-full">
        {codeSent ? t('app.continue') : t('checkin.sendCode')}
      </Button>
    </form>
  )
}

function NewPatient({ onSubmit }: { onSubmit: (r: CheckInRequest) => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState('')
  const [age, setAge] = useState('')
  const [sex, setSex] = useState<Sex | null>(null)
  const [phone, setPhone] = useState('')
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({})
  // Changing a field drops its message: the patient sees only what is still wrong.
  const fix = (field: Field) => setErrors((e) => ({ ...e, [field]: undefined }))
  const nameId = useId()
  const ageId = useId()
  const sexId = useId()

  const submit = (e: FormEvent) => {
    e.preventDefault()
    const found: Partial<Record<Field, string>> = {}
    const ageNumber = Number(age)
    const normalised = normalisePhone(phone)
    if (!name.trim()) found.name = t('checkin.nameInvalid')
    if (!/^\d{1,3}$/.test(age) || ageNumber > 120) found.age = t('checkin.ageInvalid')
    if (!sex) found.sex = t('checkin.sexInvalid')
    if (!normalised) found.phone = t('checkin.phoneInvalid')
    setErrors(found)
    if (Object.keys(found).length || !sex || !normalised) return
    onSubmit({ kind: 'new', name: name.trim(), age: ageNumber, sex, phone: normalised })
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-6">
      <div>
        <Label htmlFor={nameId}>{t('checkin.name')}</Label>
        <Input
          id={nameId}
          className="mt-2"
          maxLength={80}
          value={name}
          onChange={(e) => {
            setName(e.target.value)
            fix('name')
          }}
          aria-invalid={errors.name ? true : undefined}
          aria-describedby={errors.name ? `${nameId}-err` : undefined}
        />
        <FieldError id={`${nameId}-err`} message={errors.name ?? null} />
      </div>
      <div>
        <Label htmlFor={ageId}>{t('checkin.age')}</Label>
        <Input
          id={ageId}
          className="mt-2 max-w-48"
          inputMode="numeric"
          maxLength={3}
          value={age}
          onChange={(e) => {
            setAge(e.target.value.replace(/\D/g, ''))
            fix('age')
          }}
          aria-invalid={errors.age ? true : undefined}
          aria-describedby={errors.age ? `${ageId}-err` : undefined}
        />
        <FieldError id={`${ageId}-err`} message={errors.age ?? null} />
      </div>
      <div>
        <p id={sexId} className="text-lead font-semibold">
          {t('checkin.sex')}
        </p>
        <div
          role="radiogroup"
          aria-labelledby={sexId}
          aria-describedby={errors.sex ? `${sexId}-err` : undefined}
          className="mt-2 grid grid-cols-3 gap-3"
        >
          {(['female', 'male', 'other'] as const).map((s) => (
            <Button
              key={s}
              role="radio"
              aria-checked={sex === s}
              variant={sex === s ? 'primary' : 'secondary'}
              className={cn('px-3')}
              onClick={() => {
                setSex(s)
                fix('sex')
              }}
            >
              {t(`checkin.${s}`)}
            </Button>
          ))}
        </div>
        <FieldError id={`${sexId}-err`} message={errors.sex ?? null} />
      </div>
      <PhoneField
        value={phone}
        onChange={(v) => {
          setPhone(v)
          fix('phone')
        }}
        error={errors.phone ?? null}
      />
      <Button type="submit" className="w-full">
        {t('checkin.register')}
      </Button>
    </form>
  )
}
