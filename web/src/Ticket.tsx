import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, CircleAlert, Info, LockKeyhole, Minus, Plus, ShieldCheck } from 'lucide-react'
import { api, RequestError, type Frame, type Preview, type Side, type Ticket } from './api'
import { day, price, shareCount, usd, utc } from './format'
import { useWorkspace } from './store'
import { Button, Hint, Modal, Pair } from './ui/controls'

interface OrderProps {
  frame: Frame
  writable: boolean
  busy: boolean
  confirm: (id: string) => Promise<void>
}

function Review({
  frame,
  writable,
  busy,
  confirm,
  review,
  close,
}: OrderProps & {
  review: Preview
  close: () => void
}) {
  const { event, projected, total, command_id } = review
  const fill = event.fill!
  const buy = event.kind === 'BUY'
  const side = buy ? 'buy' : 'sell'
  const changed = review.before.version !== frame.account.version
  const due = event.state.lots.at(-1)?.due
  return (
    <Modal
      open
      close={close}
      busy={busy}
      title="Review order"
      description={`Simulation only · ${day(event.recorded_at)} at ${utc(event.recorded_at)} UTC`}
    >
      <div className="review-summary">
        <span className={buy ? 'positive' : 'negative'}>{buy ? 'Buy' : 'Sell'}</span>
        {fill.quantity} × {frame.profile.instrument_id}
        <strong>{usd(total)}</strong>
      </div>
      <dl className="details">
        <Pair label={buy ? 'Market · ask' : 'Market · bid'}>{usd(fill.price)}</Pair>
        <Pair label="Gross amount">{usd(fill.gross)}</Pair>
        <Pair label="Fee">{usd(fill.fee)}</Pair>
        <Pair label={buy ? 'Total debit' : 'Net proceeds'}>{usd(total)}</Pair>
        {!buy && due && <Pair label="Settlement">{day(due)}</Pair>}
      </dl>
      <dl className="details">
        <Pair label="Shares after fill">
          {review.before.shares} → {projected.shares}
        </Pair>
        <Pair label="Settled cash after fill">{usd(projected.settled)}</Pair>
        <Pair label="Unsettled cash after fill">{usd(projected.unsettled)}</Pair>
        <Pair label="Protective stop">{projected.stop ? usd(projected.stop) : 'Removed on exit'}</Pair>
      </dl>
      {changed && (
        <p className="warning" role="alert">
          The account changed. Close this review and check the new order.
        </p>
      )}
      {!writable && !busy && !changed && <p className="warning">Waiting for the current account.</p>}
      <div className="actions">
        <Button variant="outline" disabled={busy} onClick={close}>
          Cancel
        </Button>
        <Button
          variant={buy ? 'primary' : 'sell'}
          disabled={changed || !writable}
          onClick={async () => {
            await confirm(command_id)
            close()
          }}
        >
          {busy ? 'Submitting…' : `Confirm ${side}`}
        </Button>
      </div>
    </Modal>
  )
}

function useEstimate(ticket: Ticket, active: boolean) {
  const [ready, setReady] = useState('')
  const key = JSON.stringify(ticket)
  useEffect(() => {
    const timer = window.setTimeout(() => setReady(key), 140)
    return () => window.clearTimeout(timer)
  }, [key])
  const result = useQuery({
    queryKey: ['preview', ticket],
    queryFn: () => api.preview(ticket),
    enabled: active && key === ready,
    gcTime: 0,
    refetchInterval: 60000,
  })
  return result
}

export function OrderTicket(props: OrderProps) {
  const { frame, writable } = props
  const { draft, edit } = useWorkspace()
  const { side, quantity } = draft
  const [review, setReview] = useState<Preview | null>(null)
  const account = frame.account
  const quote = account.last_quote
  const buying = side === 'BUY'
  const protectedPrice = account.stop ? price(account.stop) : null
  const stop = buying ? (protectedPrice ?? draft.stop) : null
  const qty = Number(quantity)
  const validQuantity = /^[1-9]\d{0,9}$/.test(quantity) && qty <= 1_000_000_000
  const validStop = !buying || (!!stop && /^\d{1,12}(\.\d{1,8})?$/.test(stop) && !/^0+(\.0+)?$/.test(stop))
  const active = writable && frame.quote_status === 'CURRENT' && validQuantity && validStop
  const estimate = useEstimate(
    { expected_version: account.version, side, quantity: qty, stop },
    active && !review,
  )
  const preview = active ? estimate.data : null
  let issue = ''
  if (frame.at_capacity) issue = 'Journal full. Replay remains available.'
  else if (frame.quote_status !== 'CURRENT') issue = 'Advance to a current quote before trading.'
  else if (!validQuantity) issue = 'Enter a positive whole number of shares.'
  else if (!validStop && draft.stop) issue = 'Enter a positive price with up to 8 decimal places.'
  else if (estimate.error)
    issue =
      estimate.error instanceof RequestError
        ? estimate.error.message
        : 'Price unavailable. Check the connection.'
  function choose(value: Side) {
    edit({ side: value })
  }

  return (
    <aside className="ticket surface" aria-label="Order ticket">
      <div className="ticket-heading">
        <h2>Order ticket</h2>
        <Hint text="A simulated market order fills at the displayed ask for a buy or bid for a sale.">
          <button className="market-type">
            Market <Info />
          </button>
        </Hint>
      </div>
      <div className="side-switch" role="group" aria-label="Order side">
        <button className="buy" aria-pressed={buying} onClick={() => choose('BUY')}>
          Buy
        </button>
        <button className="sell" aria-pressed={!buying} onClick={() => choose('SELL')}>
          Sell
        </button>
      </div>
      <div className="field-block">
        <div className="field-label">
          <label htmlFor="quantity">Quantity</label>
          <span>{buying ? usd(account.settled) + ' available' : shareCount(account.shares) + ' held'}</span>
        </div>
        <div className="quantity entry">
          <Button
            size="icon"
            aria-label="Decrease quantity"
            disabled={!validQuantity || qty <= 1}
            onClick={() => edit({ quantity: String(qty - 1) })}
          >
            <Minus />
          </Button>
          <input
            id="quantity"
            inputMode="numeric"
            value={quantity}
            aria-invalid={!validQuantity}
            autoComplete="off"
            onChange={(e) => edit({ quantity: e.target.value })}
          />
          <span>shares</span>
          <Button
            size="icon"
            aria-label="Increase quantity"
            disabled={!validQuantity || qty >= 1_000_000_000}
            onClick={() => edit({ quantity: String(qty + 1) })}
          >
            <Plus />
          </Button>
        </div>
        <div className="presets">
          {[1, 2, 5, buying ? 10 : 'All'].map((value) => {
            const amount = typeof value === 'number' ? value : account.shares
            return (
              <button
                key={value}
                disabled={!buying && (!amount || amount > account.shares)}
                aria-pressed={validQuantity && qty === amount}
                onClick={() => edit({ quantity: String(amount) })}
              >
                {value}
              </button>
            )
          })}
        </div>
      </div>
      <div className="field-block protection">
        <div className="field-label">
          <label htmlFor="stop">
            <ShieldCheck />
            Protective stop
          </label>
          <span>
            {protectedPrice ? (buying ? 'Position-wide' : 'Existing') : buying ? 'Required' : 'None'}
          </span>
        </div>
        <div className="entry stop-entry">
          <span>$</span>
          <input
            id="stop"
            inputMode="decimal"
            autoComplete="off"
            aria-invalid={buying && !!draft.stop && !validStop}
            value={protectedPrice ?? (buying ? draft.stop : '')}
            readOnly={!!protectedPrice || !buying}
            placeholder={buying ? 'Below the bid' : '—'}
            onChange={(e) => edit({ stop: e.target.value })}
          />
          {protectedPrice && (
            <Hint text="Adding or reducing shares keeps this stop. Closing the position removes it.">
              <button aria-label="Why is the stop locked?">
                <LockKeyhole />
              </button>
            </Hint>
          )}
        </div>
      </div>
      <dl className="estimate">
        <Pair label={buying ? 'Est. fill price · ask' : 'Est. fill price · bid'}>
          {quote && frame.quote_status === 'CURRENT' ? usd(buying ? quote.ask : quote.bid) : '—'}
        </Pair>
        <Pair label="Trading fee">{usd(frame.profile.fee)}</Pair>
        <Pair label={buying ? 'Estimated total' : 'Net proceeds'}>{usd(preview?.total)}</Pair>
      </dl>
      {issue && (
        <p role="alert" className="warning">
          <CircleAlert />
          {issue}
        </p>
      )}
      <Button
        className="review-button"
        disabled={!preview || !!issue || estimate.isFetching}
        variant={buying ? 'primary' : 'sell'}
        onClick={() => preview && setReview(preview)}
      >
        Review order <ArrowRight />
      </Button>
      {review && <Review {...props} review={review} close={() => setReview(null)} />}
    </aside>
  )
}
