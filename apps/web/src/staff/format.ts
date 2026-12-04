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
