/** A time of day in the hospital time zone, e.g. "11:30 am". */
export function timeIST(iso: string | null): string {
  if (!iso) return ''
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(iso))
}

/** A calendar date (YYYY-MM-DD from the API) as e.g. "29 Nov 2026". */
export function dateIST(day: string): string {
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  }).format(new Date(`${day}T12:00:00+05:30`))
}

/** A date and time in the hospital time zone, e.g. "4 Dec 2026, 3:11 pm". */
export function dateTimeIST(iso: string | null): string {
  if (!iso) return ''
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(iso))
}

/** A calendar date (YYYY-MM-DD) as a short "4 Dec", for one-line verdicts. */
export function dayMonth(day: string): string {
  return new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short' }).format(
    new Date(`${day}T12:00:00+05:30`),
  )
}
