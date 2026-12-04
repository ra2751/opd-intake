import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'

import { useAuth } from './auth'
import { Dashboard } from './Dashboard'
import { Desk } from './Desk'
import { Doctor } from './Doctor'
import { FeedbackWidget } from './Feedback'
import { Governance } from './Governance'
import { LOGIN_PATH, PAGES, canOpen, homeFor, pageAt, type Page } from './guard'
import { Learning } from './Learning'
import { Login } from './Login'
import { NoShow } from './NoShow'
import { Report } from './Report'
import { navigate, usePath } from './router'
import { Settings } from './Settings'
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
  return <StaffShell page={page}>{pageBody(page)}</StaffShell>
}

/** The page for a path the role may open. Front desk and doctor pages end with the staff
 * rating widget (the manager's satisfaction card). */
function pageBody(page: Page) {
  switch (page) {
    case 'dashboard':
      return <Dashboard />
    case 'governance':
      return <Governance />
    case 'noshow':
      return <NoShow />
    case 'learning':
      return <Learning />
    case 'settings':
      return <Settings />
    case 'evalReport':
      return <Report kind="eval" />
    case 'modelCard':
      return <Report kind="modelCard" />
    case 'desk':
      return (
        <>
          <Desk />
          <FeedbackWidget />
        </>
      )
    case 'doctor':
      return (
        <>
          <Doctor />
          <FeedbackWidget />
        </>
      )
  }
}
