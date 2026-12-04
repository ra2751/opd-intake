import { clsx, type ClassValue } from 'clsx'
import { extendTailwindMerge } from 'tailwind-merge'

// tailwind-merge must know our custom theme names (index.css @theme). Without this it reads
// `text-lead` as a colour and silently drops `text-white` from the same button, which leaves
// dark text on the blue button (an axe colour-contrast failure).
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      text: ['body', 'lead', 'title', 'display', 'token'],
      radius: ['kiosk'],
    },
  },
})

/** shadcn/ui's class helper: join class names and let later Tailwind classes win. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs))
}
