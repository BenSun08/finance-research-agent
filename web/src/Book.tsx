import { ChevronRight, FileText, LockKeyhole, ShieldCheck } from 'lucide-react'
import type { Frame } from './api'
import { day, eventNames, signed, tone, usd, utc } from './format'
import { useWorkspace, type Panel } from './store'
import { Button, Pair, SymbolMark } from './ui/controls'

export function Evidence({ frame }: { frame: Frame }) {
  const { event, previous, account, timeline, cursor } = frame
  const point = timeline.at(-1)!
  const command = 'action' in event.request ? event.request : null
  const quote = command?.action.quote
  const action = event.kind
  const { seek } = useWorkspace()
  const links = event.released.map((lot) => timeline.findIndex((p) => p.command_id === lot.source_id) + 1)
  const sample = point.command_id.startsWith('sample-')
  const source = !command
    ? 'Initial funding'
    : sample
      ? 'Sample history'
      : command.action.kind === 'SETTLE'
        ? 'Settlement calendar'
        : command.action.kind === 'WATCH'
          ? quote?.source === 'ALPACA_IEX' ? 'IEX · single venue' : 'Synthetic tape'
          : 'Confirmed ticket'
  return (
    <aside className="evidence surface" aria-label="Event details">
      <div className="ticket-heading">
        <h2>Event details</h2>
        <span className="readonly">
          <LockKeyhole />
          Read-only
        </span>
      </div>
      <div className="event-head">
        <div>
          <strong>{eventNames[action]}</strong>
          <span>Event #{cursor}</span>
        </div>
        <span>
          {day(point.at)} · {utc(point.at)} UTC
        </span>
      </div>
      <dl className="details">
        <Pair label="Source">{source}</Pair>
        {quote?.sizes && (
          <Pair label="IEX size · bid / ask">{quote.sizes.bid} / {quote.sizes.ask} shares</Pair>
        )}
        {action === 'STOP' && (
          <Pair label="Recorded">{day(event.recorded_at)} · {utc(event.recorded_at)} UTC</Pair>
        )}
        {quote && (
          <Pair label="Bid / Ask">
            {usd(quote.bid)} / {usd(quote.ask)}
          </Pair>
        )}
        {event.fill && (
          <>
            <Pair label="Fill">
              {event.fill.quantity} × {usd(event.fill.price)}
            </Pair>
            <Pair label="Fee">{usd(event.fill.fee)}</Pair>
          </>
        )}
        {action === 'STOP' && <Pair label="Stop triggered at bid">≤ {usd(previous?.stop)}</Pair>}
        {frame.protection_event && frame.protection_event !== cursor && (
          <Pair label="Protection set by">
            <button className="link" onClick={() => seek(frame.protection_event!)}>
              Buy #{frame.protection_event}
            </button>
          </Pair>
        )}
        {event.reason && <Pair label="Reason">{event.reason}</Pair>}
        {links.map((link, i) => (
          <Pair key={link} label="Released proceeds">
            <button className="link" onClick={() => seek(link)}>
              #{link} · {usd(event.released[i].amount)}
            </button>
          </Pair>
        ))}
      </dl>
      <dl className="details effects">
        <Pair label="Shares">
          {previous?.shares ?? 0} → {account.shares}
        </Pair>
        <Pair label="Settled cash">
          {previous && usd(previous.settled) + ' → '}
          {usd(account.settled)}
        </Pair>
        <Pair label="Unsettled cash">{usd(account.unsettled)}</Pair>
        <Pair label="Protective stop">{usd(account.stop)}</Pair>
        <Pair label="Equity">{usd(account.equity)}</Pair>
      </dl>
      <details className="raw" key={point.command_id}>
        <summary>
          <FileText />
          Saved receipt <ChevronRight />
        </summary>
        <pre>{JSON.stringify(event, null, 2)}</pre>
      </details>
    </aside>
  )
}

function Position({ frame, writable }: { frame: Frame; writable: boolean }) {
  const { account: a, profile } = frame
  const edit = useWorkspace((s) => s.edit)
  function sell(quantity: number) {
    edit({ side: 'SELL', quantity: String(quantity) })
    const input = document.querySelector<HTMLInputElement>('#quantity')
    input?.focus({ preventScroll: true })
    input?.select()
    input?.closest('aside')?.scrollIntoView({ block: 'nearest' })
  }
  if (!a.shares) return <div className="empty">No open position at this event.</div>
  return (
    <table className="positions">
      <thead>
        <tr>
          <th>Instrument</th>
          <th>Shares</th>
          <th>Avg. cost</th>
          <th>Bid</th>
          <th>Market value</th>
          <th>Unrealized P&L</th>
          <th>Stop</th>
          {!frame.historical && <th>Actions</th>}
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>
            <span className="security">
              <SymbolMark />
              <b>{profile.instrument_id}</b>
            </span>
          </td>
          <td data-label="Shares">{a.shares}</td>
          <td data-label="Avg. cost">{usd(a.average_cost)}</td>
          <td data-label="Bid">{usd(a.last_quote?.bid)}</td>
          <td data-label="Market value">{usd(a.market_value)}</td>
          <td data-label="Unrealized P&L" className={tone(a.unrealized)}>
            {usd(a.unrealized, true)} <small>({signed(a.return_percent, '%')})</small>
          </td>
          <td data-label="Stop">
            <span className="stop-cell">
              <ShieldCheck />
              {usd(a.stop)}
            </span>
          </td>
          {!frame.historical && (
            <td>
              <div className="position-actions">
                <Button size="sm" variant="outline" disabled={!writable || a.shares <= 1} onClick={() => sell(1)}>
                  Reduce
                </Button>
                <Button size="sm" variant="outline" disabled={!writable} className="close" onClick={() => sell(a.shares)}>
                  Close
                </Button>
              </div>
            </td>
          )}
        </tr>
      </tbody>
    </table>
  )
}

function HistoryTable({ frame, orders }: { frame: Frame; orders: boolean }) {
  const { seek, horizon } = useWorkspace()
  const rows = frame.timeline
    .map((point, index) => ({ point, cursor: index + 1 }))
    .filter(({ point }) => !orders || point.price || point.kind === 'REJECTED')
    .reverse()
  if (!rows.length) return <div className="empty">No orders through this event.</div>
  return (
    <div className="history-scroll">
      <table className="history">
        <thead>
          <tr>
            <th>Event</th>
            <th>Time (UTC)</th>
            <th>Shares</th>
            <th>{orders ? 'Fill price' : 'Bid'}</th>
            <th>Fee</th>
            <th>Equity</th>
            <th>Details</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ point: p, cursor }) => (
            <tr key={p.command_id} aria-current={frame.historical && cursor === frame.cursor}>
              <td>
                <span
                  className={
                    p.kind === 'BUY' ? 'positive' : p.kind === 'SELL' || p.kind === 'STOP' ? 'negative' : ''
                  }
                >
                  {eventNames[p.kind]}
                </span>{' '}
                <small>#{cursor}</small>
              </td>
              <td>
                {day(p.at)} · {utc(p.at)}
              </td>
              <td>{p.quantity ?? '—'}</td>
              <td>{usd(orders ? p.price : p.bid)}</td>
              <td>{usd(p.fee)}</td>
              <td>{usd(p.equity)}</td>
              <td>
                <button
                  className="link"
                  aria-label={`View event ${cursor}`}
                  onClick={() => {
                    seek(cursor, frame.historical ? horizon : frame.cursor)
                    document.querySelector('.market')?.scrollIntoView({ block: 'nearest' })
                  }}
                >
                  View
                  <ChevronRight />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Book({ frame, writable }: { frame: Frame; writable: boolean }) {
  const { panel, show } = useWorkspace()
  const tabs: Panel[] = ['Positions', 'Orders', 'Activity']
  const orders = frame.timeline.filter((point) => point.price || point.kind === 'REJECTED').length
  return (
    <section className="book surface" aria-label="Portfolio">
      <div className="book-top">
        <nav aria-label="Portfolio views">
          {tabs.map((tab) => (
            <button key={tab} aria-pressed={tab === panel} onClick={() => show(tab)}>
              {tab}
              {tab !== 'Activity' && (
                <span aria-hidden="true">{tab === 'Orders' ? orders : Number(frame.account.shares > 0)}</span>
              )}
            </button>
          ))}
        </nav>
        <span className="book-version">
          Ledger v{frame.account.version} <i /> USD
        </span>
      </div>
      {panel === 'Positions' ? (
        <Position frame={frame} writable={writable && frame.quote_status === 'CURRENT'} />
      ) : (
        <HistoryTable frame={frame} orders={panel === 'Orders'} />
      )}
    </section>
  )
}
