import type {
  AnswerRequest,
  CheckInRequest,
  CheckInResponse,
  ComplaintRequest,
  ConsentRequest,
  ConsentResponse,
  FollowUpDetails,
  KioskStep,
} from './types'

// The kiosk API client. The session token lives only in memory (passed in by the caller from
// React state); nothing is written to the URL, cookies or browser storage.

export const REQUEST_TIMEOUT_MS = 30_000

export type ErrorKind = 'network' | 'invalid' | 'conflict' | 'unavailable' | 'session' | 'unknown'

export class ApiError extends Error {
  readonly status: number
  readonly kind: ErrorKind
  /** The API's own message for the patient, when it sent a plain one. */
  readonly detail: string | null

  constructor(status: number, detail: string | null) {
    super(detail ?? `API error ${status}`)
    this.status = status
    this.detail = detail
    this.kind =
      status === 0
        ? 'network'
        : status === 422
          ? 'invalid'
          : status === 409
            ? 'conflict'
            : status === 401 || status === 403 || status === 404
              ? 'session'
              : status >= 500
                ? 'unavailable'
                : 'unknown'
  }
}

export interface Session {
  id: string
  token: string
}

/** One JSON request. `headers` carries the kiosk session token (or, for staff, the sign-in
 *  token); never cookies. Errors become ApiError with the API's plain message, if any. */
export async function request<T>(
  method: 'GET' | 'POST',
  path: string,
  body?: unknown,
  headers: Record<string, string> = {},
): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method,
      headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      cache: 'no-store',
      credentials: 'omit',
    })
  } catch {
    throw new ApiError(0, null)
  }
  if (!response.ok) {
    let detail: string | null = null
    try {
      const data: unknown = await response.json()
      if (data && typeof data === 'object' && 'detail' in data && typeof data.detail === 'string') {
        detail = data.detail // plain messages only; validation lists are not shown to patients
      }
    } catch {
      /* not JSON */
    }
    throw new ApiError(response.status, detail)
  }
  return (await response.json()) as T
}

const sessionHeader = (s?: Session): Record<string, string> =>
  s ? { 'X-Session-Token': s.token } : {}

function post<T>(path: string, body: unknown, session?: Session): Promise<T> {
  return request<T>('POST', path, body, sessionHeader(session))
}

/** Which kiosk this is, so staff know where to go if an alert fires: `?kiosk=` on the kiosk's
 * start URL, else VITE_KIOSK_ID, else kiosk-1. Not patient data. */
export function kioskId(): string {
  const fromUrl = new URLSearchParams(window.location.search).get('kiosk')
  const id = (fromUrl ?? (import.meta.env.VITE_KIOSK_ID as string | undefined) ?? 'kiosk-1').toLowerCase()
  return /^[a-z0-9-]{1,32}$/.test(id) ? id : 'kiosk-1'
}

const base = (s: Session) => `/api/intake/sessions/${encodeURIComponent(s.id)}`

export const api = {
  checkIn: (body: CheckInRequest) =>
    request<CheckInResponse>('POST', '/api/intake/sessions', body, { 'X-Kiosk-Id': kioskId() }),
  consent: (s: Session, body: ConsentRequest) =>
    post<ConsentResponse>(`${base(s)}/consent`, body, s),
  complaint: (s: Session, body: ComplaintRequest) =>
    post<KioskStep>(`${base(s)}/complaint`, body, s),
  answer: (s: Session, body: AnswerRequest) => post<KioskStep>(`${base(s)}/answer`, body, s),
  confirm: (s: Session) => post<KioskStep>(`${base(s)}/confirm`, undefined, s),
  followUpDetails: (s: Session) =>
    request<FollowUpDetails>('GET', `${base(s)}/follow-up`, undefined, sessionHeader(s)),
}

/** "98765 43210" or "+91 98765-43210" -> "+919876543210"; null if not an Indian mobile. */
export function normalisePhone(raw: string): string | null {
  let digits = raw.replace(/\D/g, '')
  if (digits.length === 12 && digits.startsWith('91')) digits = digits.slice(2)
  if (digits.length === 11 && digits.startsWith('0')) digits = digits.slice(1)
  return /^[6-9]\d{9}$/.test(digits) ? `+91${digits}` : null
}
