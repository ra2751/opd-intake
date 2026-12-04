// Which staff role may open which page, and which pages are in its menu. The API enforces the
// same roles on every endpoint (app/auth/roles.py); this only decides what the browser shows.
//
// Menus (T12 Part B, Section 4), in this order:
//   manager:    Dashboard, AI Governance, No-show list, Learning, Front desk
//   admin:      the same, then Settings (kill switch, model switch)
//   front desk: Front desk
//   doctor:     Doctor
// Manager and admin land on the Dashboard after sign-in. The two report pages are opened from
// links on the dashboards, so they are not in the menu.

export type Role = 'front_desk' | 'doctor' | 'manager' | 'admin'
export type Page =
  | 'dashboard'
  | 'governance'
  | 'noshow'
  | 'learning'
  | 'desk'
  | 'settings'
  | 'doctor'
  | 'evalReport'
  | 'modelCard'

const MANAGERS: readonly Role[] = ['manager', 'admin']

export const PAGES: Record<Page, { path: string; roles: readonly Role[]; menu: boolean }> = {
  dashboard: { path: '/staff/dashboard', roles: MANAGERS, menu: true },
  governance: { path: '/staff/governance', roles: MANAGERS, menu: true },
  noshow: { path: '/staff/no-shows', roles: MANAGERS, menu: true },
  learning: { path: '/staff/learning', roles: MANAGERS, menu: true },
  desk: { path: '/staff/desk', roles: ['front_desk', 'manager', 'admin'], menu: true },
  settings: { path: '/staff/settings', roles: ['admin'], menu: true },
  doctor: { path: '/staff/doctor', roles: ['doctor'], menu: true },
  evalReport: { path: '/staff/reports/eval', roles: MANAGERS, menu: false },
  modelCard: { path: '/staff/reports/no-show-model', roles: MANAGERS, menu: false },
}

export const LOGIN_PATH = '/staff/login'

export function pageAt(path: string): Page | null {
  const found = (Object.keys(PAGES) as Page[]).find((p) => PAGES[p].path === path)
  return found ?? null
}

export function canOpen(role: Role, page: Page): boolean {
  return PAGES[page].roles.includes(role)
}

/** The pages in a role's menu, in menu order. */
export function pagesFor(role: Role): Page[] {
  return (Object.keys(PAGES) as Page[]).filter((p) => PAGES[p].menu && canOpen(role, p))
}

/** Where a role lands after signing in: the first page in its menu. */
export function homeFor(role: Role): Page {
  return pagesFor(role)[0] ?? 'desk'
}
