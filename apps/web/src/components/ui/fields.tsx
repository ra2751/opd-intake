import type { InputHTMLAttributes, LabelHTMLAttributes, TextareaHTMLAttributes } from 'react'

import { cn } from '@/lib/utils'

// shadcn/ui Input, Textarea and Label, restyled for the kiosk: large text, thick borders,
// at least 64 px tall. Autocomplete is off: a shared kiosk must not remember patient details.

const field =
  'w-full rounded-kiosk border-2 border-line-strong bg-surface px-5 text-lead text-ink ' +
  'placeholder:text-ink-muted aria-[invalid=true]:border-danger'

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return <input autoComplete="off" className={cn(field, 'min-h-16', className)} {...props} />
}

export function Textarea({ className, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea autoComplete="off" className={cn(field, 'min-h-40 py-4', className)} {...props} />
  )
}

export function Label({ className, ...props }: LabelHTMLAttributes<HTMLLabelElement>) {
  return <label className={cn('block text-lead font-semibold text-ink', className)} {...props} />
}
