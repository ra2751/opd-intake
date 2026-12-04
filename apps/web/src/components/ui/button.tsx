import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import type { ButtonHTMLAttributes } from 'react'

import { cn } from '@/lib/utils'

// shadcn/ui Button, restyled with the kiosk tokens. Every size is at least 48 px tall; the
// kiosk size is 4rem (64 px on the laptop, 80 px on the portrait kiosk).
const buttonVariants = cva(
  'inline-flex items-center justify-center gap-3 rounded-kiosk font-semibold select-none ' +
    'transition-colors duration-75 disabled:cursor-not-allowed disabled:opacity-60 ' +
    'active:translate-y-px',
  {
    variants: {
      variant: {
        primary:
          'bg-primary text-white hover:bg-primary-strong active:bg-primary-strong ' +
          'border-2 border-primary',
        secondary:
          'bg-surface text-primary border-2 border-primary hover:bg-primary-soft ' +
          'active:bg-primary-soft',
        quiet: 'bg-transparent text-ink border-2 border-line-strong hover:bg-surface',
        danger: 'bg-danger text-white border-2 border-danger hover:bg-danger-strong',
        onDanger: 'bg-white text-danger border-2 border-white hover:bg-danger-soft',
      },
      size: {
        kiosk: 'min-h-16 px-8 py-3 text-lead',
        md: 'min-h-12 px-5 py-2 text-body',
      },
    },
    defaultVariants: { variant: 'primary', size: 'kiosk' },
  },
)

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {
  asChild?: boolean
}

export function Button({ className, variant, size, asChild = false, ...props }: ButtonProps) {
  const Comp = asChild ? Slot : 'button'
  return (
    <Comp
      type={asChild ? undefined : (props.type ?? 'button')}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  )
}
