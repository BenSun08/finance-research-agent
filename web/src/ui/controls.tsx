import { useId } from 'react'
import type { ComponentProps, ReactElement, ReactNode } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import * as Tooltip from '@radix-ui/react-tooltip'
import { cva, type VariantProps } from 'class-variance-authority'
import { clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'
import { X } from 'lucide-react'

const button = cva(
  'inline-flex items-center justify-center shrink-0 gap-2 whitespace-nowrap rounded-lg font-medium transition-colors disabled:pointer-events-none disabled:opacity-45',
  {
    variants: {
      variant: {
        primary: 'bg-mint text-ink hover:bg-[#76f1c4]',
        sell: 'bg-coral text-ink hover:bg-[#ff9ca9]',
        outline: 'text-copy border border-line hover:bg-raised hover:border-dim',
        ghost: 'text-muted hover:text-copy hover:bg-raised',
        active: 'text-copy bg-raised',
      },
      size: {
        default: 'h-10 px-4 text-sm',
        sm: 'h-8 px-3 text-[13px]',
        icon: 'size-8',
      },
    },
    defaultVariants: { variant: 'ghost', size: 'default' },
  },
)

type ButtonProps = ComponentProps<'button'> & VariantProps<typeof button>

export function Button({ className, variant, size, ...props }: ButtonProps) {
  return <button type="button" className={twMerge(clsx(button({ variant, size }), className))} {...props} />
}

export function Hint({ text, children }: { text: string; children: ReactElement }) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>{children}</Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content sideOffset={7} className="tip">
          {text}
          <Tooltip.Arrow className="fill-raised" />
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  )
}

export function IconButton({ label, ...props }: ButtonProps & { label: string }) {
  return (
    <Hint text={label}>
      <Button aria-label={label} size="icon" {...props} />
    </Hint>
  )
}

interface ModalProps {
  open: boolean
  close: () => void
  title: string
  description: string
  children: ReactNode
  busy?: boolean
}

export function Modal({ open, close, title, description, children, busy }: ModalProps) {
  return (
    <Dialog.Root
      open={open}
      onOpenChange={(value) => {
        if (!value && !busy) close()
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className="modal">
          <Dialog.Title>{title}</Dialog.Title>
          <Dialog.Description>{description}</Dialog.Description>
          <Dialog.Close asChild>
            <Button size="icon" aria-label="Close dialog" disabled={busy} className="absolute right-5 top-5">
              <X />
            </Button>
          </Dialog.Close>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

export function SymbolMark() {
  const gradient = useId()
  return (
    <svg className="symbol-mark" viewBox="0 0 40 40" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id={gradient} x1="3" y1="2" x2="36" y2="40" gradientUnits="userSpaceOnUse">
          <stop stopColor="#b2a6ff" />
          <stop offset="1" stopColor="#6d52e0" />
        </linearGradient>
      </defs>
      <rect x="0" y="0" width="40" height="40" rx="12" fill={`url(#${gradient})`} />
      <path d="M22 6c-.5 10-2 12-14 15 10 1 11 3 11 13 2-10 4-12 14-15C23 18 22 16 22 6Z" fill="white" />
      <path d="M12 8c0 4-1 5-5 6 4 0 5 1 5 5 1-4 2-5 6-6-4 0-5-1-6-5Z" fill="#e6dfff" />
    </svg>
  )
}

export function Pair({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="pair">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}
