import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'

import { useAuth } from './auth'
import { Desk } from './Desk'
import { Doctor } from './Doctor'
import { LOGIN_PATH, PAGES, canOpen, homeFor, pageAt } from './guard'
import { Login } from './Login'
import { navigate, usePath } from './router'
import { PageTitle, StaffShell } from './ui'

/** The staff side: sign-in, then only the pages the role may open (route guard). */
export function StaffApp() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const path = usePath()
  const page = pageAt(path)

  useEffect(() => {
    if (!user && path !== LOGIN_PATH) navigate(LOGIN_PATH, true)
    else if (user && (path === LOGIN_PATH || path === '/staff' || path === '/staff/'))
      navigate(PAGES[homeFor(user.role)].path, true)
  }, [user, path])

  if (!user) {
    return (
      <StaffShell page={null}>
        <Login />
      </StaffShell>
    )
  }
  if (page === null) {
    return (
      <StaffShell page={null}>
        <PageTitle>{t('staff.notFound')}</PageTitle>
      </StaffShell>
    )
  }
  if (!canOpen(user.role, page)) {
    const home = homeFor(user.role)
    return (
      <StaffShell page={null}>
        <PageTitle>{t('staff.noAccess.title')}</PageTitle>
        <p className="mb-6 text-body">{t('staff.noAccess.body', { role: t(`staff.roles.${user.role}`) })}</p>
        <Button size="md" className="self-start" onClick={() => navigate(PAGES[home].path)}>
          {t('staff.noAccess.go', { page: t(`staff.pages.${home}`) })}
        </Button>
      </StaffShell>
    )
  }
  return <StaffShell page={page}>{page === 'desk' ? <Desk /> : <Doctor />}</StaffShell>
}
