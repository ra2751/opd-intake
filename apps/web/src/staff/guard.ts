// Which staff role may open which page. The API enforces the same roles on every endpoint
// (app/auth/roles.py); this only decides what the browser shows. Manager pages come in Part B.

export type Role = 'front_desk' | 'doctor' | 'manager' | 'admin'
export type Page = 'desk' | 'doctor'

export const PAGES: Record<Page, { path: string; roles: readonly Role[] }> = {
  desk: { path: '/staff/desk', roles: ['front_desk', 'manager', 'admin'] },
  doctor: { path: '/staff/doctor', roles: ['doctor'] },
}

export const LOGIN_PATH = '/staff/login'

export function pageAt(path: string): Page | null {
  const found = (Object.keys(PAGES) as Page[]).find((p) => PAGES[p].path === path)
  return found ?? null
}

export function canOpen(role: Role, page: Page): boolean {
  return PAGES[page].roles.includes(role)
}

export function pagesFor(role: Role): Page[] {
  return (Object.keys(PAGES) as Page[]).filter((p) => canOpen(role, p))
}

/** Where a role lands after signing in. */
export function homeFor(role: Role): Page {
  return pagesFor(role)[0] ?? 'desk'
}
