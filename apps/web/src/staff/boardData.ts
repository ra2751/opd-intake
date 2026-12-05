import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'

import type { AuditChange, StaffApi } from './api'
import { useAuth } from './auth'

// Data helpers for the manager console pages (board.tsx holds the components).

export const BOARD_POLL_MS = 30_000

/** Load one console endpoint with the signed-in staff member's token. */
export function useBoard<T>(key: string, load: (api: StaffApi) => Promise<T>, poll = BOARD_POLL_MS) {
  const { api, guard } = useAuth()
  return useQuery({
    queryKey: ['board', key],
    queryFn: () => guard(() => load(api!)),
    enabled: api !== null,
    refetchInterval: poll,
  })
}

export const pct = (value: number) => `${(value * 100).toFixed(1)}%`
export const mins = (value: number) => `${value.toFixed(1)} min`
export const rupees = (value: number) => `₹${value.toFixed(2)}`
export const outOf5 = (value: number) => `${value.toFixed(1)} / 5`

export function errorText(error: unknown, fallback: string): string {
  return error instanceof ApiError && error.detail ? error.detail : fallback
}

/** A readable name for who made an audited change: "Admin (admin@demo-hospital.test)", the role
 * alone when no email was stored (older rows), or "Demo-day seed". Never the raw user id. */
export function useWho(): (change: AuditChange) => string {
  const { t } = useTranslation()
  return (change) => {
    if (change.seed) return t('staff.seed')
    const known = ['front_desk', 'doctor', 'manager', 'admin'] as const
    const role = (known as readonly string[]).includes(change.role)
      ? t(`staff.roles.${change.role as (typeof known)[number]}`)
      : change.role
    return change.by_email ? t('staff.whoWithEmail', { role, email: change.by_email }) : role
  }
}
