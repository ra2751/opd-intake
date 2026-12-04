import { useMutation, useQuery } from '@tanstack/react-query'
import { useId, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Input, Label } from '@/components/ui/fields'
import { ErrorBanner } from '@/kiosk/Shell'

import { authApi, type SignIn } from './api'
import { useAuth } from './auth'
import type { Role } from './guard'
import { PageTitle } from './ui'

export function Login() {
  const { t } = useTranslation()
  const { signIn, notice } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const emailId = useId()
  const passwordId = useId()
  const config = useQuery({ queryKey: ['auth-config'], queryFn: authApi.config, staleTime: 60_000 })
  const login = useMutation<SignIn, Error, () => Promise<SignIn>>({
    mutationFn: (call) => call(),
    onSuccess: signIn,
  })
  const failure =
    login.error instanceof ApiError && login.error.status !== 401 && login.error.detail
      ? login.error.detail
      : login.error
        ? t('login.failed')
        : null

  const submit = (e: FormEvent) => {
    e.preventDefault()
    login.mutate(() => authApi.login(email, password))
  }
  const demoRoles: Role[] = config.data?.demo_mode ? config.data.demo_roles : []

  return (
    <div className="mx-auto w-full max-w-lg">
      <PageTitle sub={t('login.intro')}>{t('login.title')}</PageTitle>
      {notice === 'expired' ? <ErrorBanner message={t('staff.expired')} /> : null}
      {failure ? <ErrorBanner message={failure} /> : null}
      <form
        onSubmit={submit}
        className="flex flex-col gap-5 rounded-kiosk border-2 border-line bg-surface p-6"
      >
        <div>
          <Label htmlFor={emailId} className="text-body">
            {t('login.email')}
          </Label>
          <Input
            id={emailId}
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="mt-2 min-h-12 text-body"
          />
        </div>
        <div>
          <Label htmlFor={passwordId} className="text-body">
            {t('login.password')}
          </Label>
          <Input
            id={passwordId}
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-2 min-h-12 text-body"
          />
        </div>
        <Button type="submit" size="md" disabled={login.isPending}>
          {login.isPending ? t('staff.saving') : t('login.submit')}
        </Button>
      </form>
      {demoRoles.length ? (
        <section aria-labelledby="demo-title" className="mt-8">
          <h2 id="demo-title" className="text-lead font-bold">
            {t('login.demoTitle')}
          </h2>
          <p className="mb-3 text-base text-ink-muted">{t('login.demoNote')}</p>
          <div className="grid gap-3 sm:grid-cols-2">
            {demoRoles.map((role) => (
              <Button
                key={role}
                variant="secondary"
                size="md"
                disabled={login.isPending}
                onClick={() => login.mutate(() => authApi.demoLogin(role))}
              >
                {t(`staff.roles.${role}`)}
              </Button>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  )
}
