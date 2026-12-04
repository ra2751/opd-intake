import { NONE_OF_THESE } from '@/api/types'

/** Checklist ticks: "None of these" cannot go with a sign; "I am not sure..." can. */
export function toggleSign(selected: readonly string[], option: string): string[] {
  if (selected.includes(option)) return selected.filter((s) => s !== option)
  if (option === NONE_OF_THESE) return [NONE_OF_THESE]
  return [...selected.filter((s) => s !== NONE_OF_THESE), option]
}

const TIME = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  weekday: 'long',
  day: 'numeric',
  month: 'long',
  hour: 'numeric',
  minute: '2-digit',
})

/** Slot time in the hospital's time zone, e.g. "Friday, 4 December at 10:20 am". */
export function formatSlot(iso: string): string {
  return TIME.format(new Date(iso))
}
