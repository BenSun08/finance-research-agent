import type { Kind } from './api'

export const eventNames: Record<Kind, string> = {
  BUY: 'Buy',
  SELL: 'Sell',
  STOP: 'Stop exit',
  FUND: 'Funding',
  MARK: 'Quote',
  SETTLE: 'Settlement',
  REJECTED: 'Rejected',
}
export function price(value: string | null | undefined): string {
  if (value == null) return '—'
  return value.replace(/(\.\d{2}\d*?)0+$/, '$1')
}
export function usd(value: string | null | undefined, sign = false): string {
  if (value == null) return '—'
  const negative = value.startsWith('-')
  const absolute = price(value.replace(/^-/, ''))
  const [whole, cents] = absolute.split('.')
  const prefix = negative ? '−' : sign && value !== '0.00' ? '+' : ''
  return prefix + '$' + whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + (cents ?? '00')
}
export function signed(value: string | null, unit = '') {
  if (value == null) return '—'
  return (value.startsWith('-') || value === '0.00' ? '' : '+') + value.replace('-', '−') + unit
}
export function tone(value: string | null) {
  if (!value || value === '0.00') return ''
  return value.startsWith('-') ? 'negative' : 'positive'
}
export function shareCount(quantity: number) {
  return `${quantity} ${quantity === 1 ? 'share' : 'shares'}`
}
export function utc(value: string) {
  return value.slice(11, 19)
}
const dayFormat = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  timeZone: 'UTC',
})
export function day(value: string) {
  return dayFormat.format(new Date(value))
}
