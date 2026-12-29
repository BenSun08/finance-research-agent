// Decimal strings cross this boundary unchanged. The service prices every ticket.
export type Side = 'BUY' | 'SELL'
export type Kind = Side | 'STOP' | 'SETTLE' | 'FUND' | 'MARK' | 'REJECTED'
export type Quote = {
  source: 'SYNTHETIC'
  sequence: number
  observed_at: string
  bid: string
  ask: string
}
type Balance = {
  version: number
  shares: number
  cost: string
  settled: string
  realized: string
  stop: string | null
  last_quote: Quote | null
}
type Lot = { source_id: string; due: string; amount: string }
type Profile = {
  instrument_id: string
  capital: string
  fee: string
  max_exposure: string
  max_stop_risk: string
  slippage_bps: number
  funded_at: string
}
export type Receipt = {
  kind: Kind
  request:
    | Profile
    | {
        command_id: string
        expected_version: number
        action: { kind: Side | 'WATCH' | 'SETTLE'; quantity?: number; stop?: string; quote?: Quote }
      }
  recorded_at: string
  fill: { price: string; quantity: number; gross: string; fee: string } | null
  released: Lot[]
  state: Balance & { effective_at: string; lots: Lot[] }
  reason: string | null
}
type Account = Balance & {
  average_cost: string | null
  market_value: string
  return_percent: string | null
  unrealized: string
  unsettled: string
  equity: string
}
export type Point = {
  command_id: string
  kind: Kind
  at: string
  bid: string | null
  price: string | null
  quantity: number | null
  fee: string | null
  equity: string
}
export type Frame = {
  profile: Profile
  cursor: number
  historical: boolean
  account: Account
  event: Receipt
  previous: Balance | null
  protection_event: number | null
  timeline: Point[]
  quote_status: 'CURRENT' | 'CARRIED' | 'UNAVAILABLE'
  change: string | null
  change_percent: string | null
  next_step: 'WATCH' | 'SETTLE' | null
  at_capacity: boolean
}
export type Ticket = {
  side: Side
  quantity: number
  expected_version: number
  stop: string | null
}
export type Preview = {
  command_id: string
  total: string
  before: Account
  projected: Account
  event: Receipt
}
export type Update = { cursor: number; version: number; quote: Quote | null; health: 'OK' }

const failures: Record<string, string> = {
  STALE_VERSION: 'The account changed. Review the latest quote and order again.',
  REVIEW_EXPIRED: 'This review expired. Review the order again.',
  JOURNAL_UNAVAILABLE: 'The service could not verify the ledger. Trading is unavailable.',
  SESSION_REQUIRED: 'Local session expired. Reconnecting…',
  QUOTE_UNAVAILABLE: 'Advance to a current quote before trading.',
  CASH_LIMIT: 'Not enough settled cash to cover this order and its fee.',
  EXPOSURE_LIMIT: 'This order would exceed the exposure limit.',
  RISK_LIMIT: 'The combined position would exceed the stop risk limit.',
  ENTRY_STOP_INVALID: 'Set the protective stop below the current bid.',
  FEE_EXCEEDS_GROSS: 'The remaining position would not cover its exit fee.',
  STOP_CONFLICT: 'Use the existing protective stop for the entire position.',
  INSUFFICIENT_SHARES: 'The quantity exceeds the shares held.',
  INVALID_INPUT: 'Check the share quantity and protective stop.',
  JOURNAL_FULL: 'The synthetic journal is full. Only replay is available.',
  RECEIPT_NOT_FOUND: 'No receipt found for this command.',
  END_OF_TAPE: 'No further synthetic quotes are available.',
}

export class RequestError extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
  ) {
    super(failures[code] ?? 'The service could not complete this request.')
  }
}

async function request<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/' + path, {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000),
    cache: 'no-store',
    ...(body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Folio-Request': '1' },
      body: JSON.stringify(body),
    }),
  })
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    throw new RequestError(data.detail, response.status)
  }
  return response.json()
}

export const api = {
  current: () => request<Frame>('frame'),
  replay: (at: number, signal: AbortSignal) => request<Frame>('frame?at=' + at, undefined, signal),
  preview: (ticket: Ticket) => request<Preview>('preview', ticket),
  receipt: (id: string) => request<Receipt>('receipts/' + encodeURIComponent(id)),
  confirm: (id: string) => request<Receipt>('confirm', { command_id: id, decision: 'CONFIRM' }),
  advance: (id: string, version: number) =>
    request<Receipt>('advance', { command_id: id, expected_version: version }),
}
