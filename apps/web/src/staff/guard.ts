// Which staff role may open which page, and which pages are in its menu. The API enforces the
// same roles on every endpoint (app/auth/roles.py); this only decides what the browser shows.
//
// Menus (T12 Part B, Section 4), in this order:
//   manager:    Dashboard, AI Governance, No-show list, Learning, Front desk
//   admin:      the same, then Settings (kill switch, model switch)
//   front desk: Front desk, No-show list (the desk makes the reminder calls and ticks "Done")
//   doctor:     Doctor
// Each role lands on the first page of its menu: manager and admin on the Dashboard, the front
// desk on the Front desk. The two report pages are opened from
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

export const PAGES: Record<Page, { path: string; roles: readonly Role[] }> = {
  dashboard: { path: '/staff/dashboard', roles: MANAGERS },
  governance: { path: '/staff/governance', roles: MANAGERS },
  noshow: { path: '/staff/no-shows', roles: ['front_desk', 'manager', 'admin'] },
  learning: { path: '/staff/learning', roles: MANAGERS },
  desk: { path: '/staff/desk', roles: ['front_desk', 'manager', 'admin'] },
  settings: { path: '/staff/settings', roles: ['admin'] },
  doctor: { path: '/staff/doctor', roles: ['doctor'] },
  evalReport: { path: '/staff/reports/eval', roles: MANAGERS },
  modelCard: { path: '/staff/reports/no-show-model', roles: MANAGERS },
}

const MANAGER_MENU: readonly Page[] = ['dashboard', 'governance', 'noshow', 'learning', 'desk']

/** Each role's menu, in order. Every page listed must be one the role may open. */
export const MENUS: Record<Role, readonly Page[]> = {
  manager: MANAGER_MENU,
  admin: [...MANAGER_MENU, 'settings'],
  front_desk: ['desk', 'noshow'],
  doctor: ['doctor'],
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
  return MENUS[role].filter((p) => canOpen(role, p))
}

/** Where a role lands after signing in: the first page in its menu. */
export function homeFor(role: Role): Page {
  return pagesFor(role)[0] ?? 'desk'
}
