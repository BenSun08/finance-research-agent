// Decimal strings cross this boundary unchanged. The service prices every ticket.
export type Side = 'BUY' | 'SELL'
export type Kind = Side | 'STOP' | 'SETTLE' | 'FUND' | 'MARK' | 'REJECTED'
export type Quote = {
  source: 'SYNTHETIC' | 'ALPACA_IEX'
  sequence: number
  observed_at: string
  bid: string
  ask: string
  sizes?: { unit: 'SHARES'; bid: number; ask: number }
  submicro_ns?: number
}
export type Monitor = {
  status: 'CURRENT' | 'STALE' | 'RECOVERING' | 'DISCONNECTED' | 'BLOCKED' | 'OUTSIDE_SESSION'
  reason: string | null
  checked_at: string | null
  through: string | null
  expires_in_ms: number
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
  profile: 'folio-synthetic-v1' | 'folio-iex-paper-v1'
  instrument_id: string
  max_quote_age_seconds: number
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
  quote_status: 'CURRENT' | 'CARRIED' | 'UNAVAILABLE' | 'STALE'
  monitor: Monitor | null
  recent_bids: { bid: string; at: string }[]
  expiresAt?: number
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
  requestedAt: number
}
export type Update = { cursor: number; version: number; quote: Quote | null; health: 'OK'; monitor: Monitor | null }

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
  JOURNAL_FULL: 'There is no room for a new order. Replay remains available.',
  STALE_QUOTE: 'Quote expired. Wait for a fresh quote and review again.',
  QUOTE_CHANGED: 'The spread changed. Review the new price before submitting.',
  INSUFFICIENT_SIZE: 'The displayed size cannot cover the full quantity.',
  CREDENTIALS_MISSING: 'Alpaca credentials are missing on the local service.',
  AUTH_FAILED: 'The source could not authenticate the local service.',
  PERMISSION_DENIED: 'The source denied access to this feed.',
  RATE_LIMITED: 'The quote request limit was reached. Retrying automatically.',
  DISCONNECTED: 'Quote feed disconnected. The service will check missed bids on reconnect.',
  RECOVERING: 'Checking same-feed history for missed stop triggers.',
  HISTORY_INCOMPLETE: 'History is incomplete. Waiting for matching quotes.',
  HISTORY_CONFLICT: 'Quote history is inconsistent. Recovery is paused.',
  HISTORY_LIMIT: 'The history window exceeded its page limit.',
  WRONG_FEED: 'The quote source could not be verified.',
  WRONG_INSTRUMENT: 'The quote symbol does not match this book.',
  INVALID_QUOTE: 'A quote failed validation.',
  FUTURE_QUOTE: 'The quote or service clock is ahead of the current time.',
  OUTSIDE_SESSION: 'Outside the configured regular trading sessions.',
  MONITOR_FAILED: 'The service could not verify the latest quote interval.',
  RECEIPT_NOT_FOUND: 'No receipt found for this command.',
  END_OF_TAPE: 'No further synthetic quotes are available.',
}

export function feedIssue(monitor: Monitor) {
  return failures[monitor.reason ?? monitor.status] ?? 'Waiting for verified market data.'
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
  current: async () => {
    // Start the timer before the read. A slow response cannot extend quote life.
    const start = performance.now()
    const frame = await request<Frame>('frame')
    if (frame.monitor?.status === 'CURRENT') frame.expiresAt = start + frame.monitor.expires_in_ms
    return frame
  },
  replay: (at: number, signal: AbortSignal) => request<Frame>('frame?at=' + at, undefined, signal),
  preview: async (ticket: Ticket) => {
    const requestedAt = performance.now()
    return { ...(await request<Preview>('preview', ticket)), requestedAt }
  },
  receipt: (id: string) => request<Receipt>('receipts/' + encodeURIComponent(id)),
  confirm: (id: string) => request<Receipt>('confirm', { command_id: id, decision: 'CONFIRM' }),
  advance: (id: string, version: number) =>
    request<Receipt>('advance', { command_id: id, expected_version: version }),
}
