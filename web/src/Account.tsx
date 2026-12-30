import { useState } from 'react'
import interLicense from '@fontsource-variable/inter/LICENSE?url'
import { CircleHelp, FlaskConical, History, Info, LayoutDashboard, LockKeyhole, Radio } from 'lucide-react'
import { useWorkspace } from './store'
import { feedIssue, type Frame } from './api'
import type { Connection } from './session'
import { day, shareCount, tone, usd, utc } from './format'
import { Button, IconButton, Modal, Pair } from './ui/controls'

function Rules({ frame, close }: { frame: Frame; close: () => void }) {
  const policy = frame.profile
  return (
    <Modal
      open
      close={close}
      title="Simulation rules"
      description="One instrument. A local simulated USD cash account."
    >
      <dl className="details">
        <Pair label="Starting cash">{usd(policy.capital)}</Pair>
        <Pair label="Fee per fill">{usd(policy.fee)}</Pair>
        <Pair label="Slippage">{policy.slippage_bps} bps</Pair>
        <Pair label="Maximum exposure">{usd(policy.max_exposure)}</Pair>
        <Pair label="Maximum stop risk">{usd(policy.max_stop_risk)}</Pair>
        {frame.monitor && (
          <>
            <Pair label="Maximum quote age">{policy.max_quote_age_seconds} s</Pair>
            <Pair label="Feed status">{frame.monitor.status.replaceAll('_', ' ')}</Pair>
            {frame.monitor.through && (
              <Pair label="Verified through">
                {day(frame.monitor.through)} · {utc(frame.monitor.through)} UTC
              </Pair>
            )}
          </>
        )}
      </dl>
      <div className="explanation">
        <p>
          Buy at the ask with settled cash. Sell at the bid. Sale proceeds settle on the next business day in
          the configured calendar.
        </p>
        <p>
          A new position needs a protective stop below the bid. Adding shares keeps the same stop. A bid at or
          below it exits the entire position, even across a gap.
        </p>
        {frame.monitor ? (
          <>
            <p>{policy.profile === 'folio-iex-paper-v1'
              ? 'Alpaca IEX covers one venue. Displayed sizes are in shares. A simulated fill requires sufficient size.'
              : 'This synthetic drill pauses quotes, disconnects and recovers a brief drop to $94.'}</p>
            <p>The local service checks bids while the browser is closed. A gap pauses orders until
              same-feed history is reconciled. Only a confirmed stop can sell unattended.</p>
          </>
        ) : (
          <p>Next quote advances a fixed synthetic clock. No prices arrive unattended.</p>
        )}
        <p>Replay is read-only. This simulation has no broker or Work connection.</p>
      </div>
      <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer" className="attribution">
        TradingView Lightweight Charts™
        <br />
        Copyright (с) 2025 TradingView, Inc. https://www.tradingview.com/
      </a>
      <a href="/assets/licenses.md" download className="attribution">
        Third-party licenses
      </a>
      <a href={interLicense} download="Inter-LICENSE.txt" className="attribution">
        Inter font license
      </a>
    </Modal>
  )
}

interface HeaderProps {
  frame: Frame
  connection: Connection
  busy: boolean
}

export function Header({ frame, connection, busy }: HeaderProps) {
  const [help, setHelp] = useState(false)
  const { cursor, seek, resume } = useWorkspace()
  const replay = cursor !== null
  return (
    <header>
      <div className="bar shell">
        <div className="brand">
          <img src="/folio.svg" alt="" width="31" height="31" />
          Folio
        </div>
        <nav aria-label="Workspace">
          <button aria-current={!replay ? 'page' : undefined} onClick={resume}>
            <LayoutDashboard />
            Workbench
          </button>
          <button
            disabled={busy}
            aria-current={replay ? 'page' : undefined}
            onClick={() => {
              if (!replay) seek(frame.cursor, frame.cursor)
            }}
          >
            <History />
            Replay
          </button>
        </nav>
        <div className="status-group">
          <span className="simulation">
            <FlaskConical />
            Simulation
          </span>
          <span className={`connection ${connection.toLowerCase()}`} role="status">
            <i />
            <span>{frame.monitor && <span className="service-label">Service · </span>}{connection}</span>
          </span>
          <IconButton label="Simulation rules" onClick={() => setHelp(true)}>
            <CircleHelp />
          </IconButton>
        </div>
      </div>
      {help && <Rules frame={frame} close={() => setHelp(false)} />}
    </header>
  )
}

function Sparkline({ frame }: { frame: Frame }) {
  const values = frame.timeline.map((point) => Number(point.equity))
  const low = Math.min(...values)
  const high = Math.max(...values)
  if (low === high) return null
  const points = values
    .map((v, i) => `${(i * 96) / (values.length - 1)},${30 - ((v - low) * 27) / (high - low)}`)
    .join(' ')
  return (
    <svg className="spark" aria-hidden="true" viewBox="0 0 96 36" preserveAspectRatio="none">
      <defs>
        <linearGradient id="spark" x1="0" y1="0" x2="0" y2="1">
          <stop stopColor="currentColor" stopOpacity=".25" />
          <stop offset="1" stopColor="currentColor" stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon points={`0,36 ${points} 96,36`} fill="url(#spark)" />
      <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  )
}

type DetailsProps = { frame: Frame; close: () => void }

function Equity({ frame, close }: DetailsProps) {
  const { horizon, seek } = useWorkspace()
  const a = frame.account
  const at = frame.monitor && a.last_quote ? a.last_quote.observed_at : frame.event.state.effective_at
  return (
    <Modal
      open
      close={close}
      title="Account equity"
      description={`Ledger v${a.version} · ${day(at)} · ${utc(at)} UTC`}
    >
      <dl className="details">
        <Pair label="Settled cash">{usd(a.settled)}</Pair>
        <Pair label="Unsettled cash">{usd(a.unsettled)}</Pair>
        <Pair label={a.shares ? `${shareCount(a.shares)} × ${usd(a.last_quote?.bid)} bid` : 'Market value'}>
          {usd(a.market_value)}
        </Pair>
        <Pair label="Total equity">
          <strong>{usd(a.equity)}</strong>
        </Pair>
      </dl>
      <dl className="details">
        <Pair label="Starting cash">{usd(frame.profile.capital)}</Pair>
        <Pair label="Remaining cost basis">{usd(a.cost)}</Pair>
        <Pair label="Realized P&L">{usd(a.realized, true)}</Pair>
        <Pair label="Unrealized P&L">{usd(a.unrealized, true)}</Pair>
      </dl>
      {frame.quote_status !== 'CURRENT' && a.last_quote && (
        <p className="warning">
          Valued at the last bid from {day(a.last_quote.observed_at)} · {utc(a.last_quote.observed_at)} UTC.
        </p>
      )}
      <div className="actions">
        <Button
          variant="outline"
          onClick={() => {
            close()
            seek(frame.cursor, frame.historical ? horizon : frame.cursor)
          }}
        >
          View ledger event #{frame.cursor}
        </Button>
      </div>
    </Modal>
  )
}

function PendingCash({ frame, close }: DetailsProps) {
  const { horizon, seek } = useWorkspace()
  const lots = frame.event.state.lots
  return (
    <Modal
      open
      close={close}
      title="Unsettled cash"
      description="Sale proceeds become available after settlement."
    >
      <dl className="details">
        <Pair label="Pending proceeds">{usd(frame.account.unsettled)}</Pair>
        {lots.map((lot) => {
          const source = frame.timeline.findIndex((p) => p.command_id === lot.source_id) + 1
          return (
            <Pair key={lot.source_id} label={`Due ${day(lot.due)}`}>
              <button
                className="link"
                aria-label={`View sale at event ${source}`}
                onClick={() => {
                  close()
                  seek(source, frame.historical ? horizon : frame.cursor)
                }}
              >
                #{source} · {usd(lot.amount)}
              </button>
            </Pair>
          )
        })}
      </dl>
      <p className="explanation">
        {lots.length ? 'Select a sale to replay its receipt.' : 'No outstanding sales at this event.'}
      </p>
    </Modal>
  )
}

export function Summary({ frame, busy }: { frame: Frame; busy: boolean }) {
  const [details, setDetails] = useState<'equity' | 'unsettled' | null>(null)
  const seek = useWorkspace((s) => s.seek)
  const a = frame.account
  const numbers = [
    ['Account equity', a.equity],
    ['Settled cash', a.settled],
    ['Unsettled cash', a.unsettled],
    ['Market value', a.market_value],
    ['Unrealized P&L', a.unrealized],
    ['Realized P&L', a.realized],
  ]
  return (
    <>
      <dl className="summary" aria-label="Account balances">
        {numbers.map(([label, value], i) => (
          <div key={label}>
            <dt>
              {label === 'Unsettled cash' || label === 'Account equity' ? (
                <button
                  className="cash-details"
                  disabled={busy}
                  aria-haspopup="dialog"
                  onClick={() => {
                    if (frame.historical) seek(frame.cursor)
                    setDetails(label === 'Account equity' ? 'equity' : 'unsettled')
                  }}
                >
                  {label}
                  <Info />
                </button>
              ) : (
                label
              )}
            </dt>
            <dd className={i >= 4 ? tone(value) : ''}>{usd(value, i >= 4)}</dd>
            {i === 0 && <Sparkline frame={frame} />}
          </div>
        ))}
      </dl>
      {details === 'unsettled' && <PendingCash frame={frame} close={() => setDetails(null)} />}
      {details === 'equity' && <Equity frame={frame} close={() => setDetails(null)} />}
    </>
  )
}

export function FrameStatus({ stale, frame }: { stale: boolean; frame: Frame }) {
  const { resume, cursor } = useWorkspace()
  const feed = frame.monitor
  if (!stale && cursor === null && feed && feed.status !== 'CURRENT') {
    return (
      <div className="banner stale" role="alert">
        <Radio />
        <span>{feedIssue(feed)} {frame.account.shares > 0 && 'Stop monitoring is pending.'}</span>
        {feed.through && <small>Last verified · {day(feed.through)} · {utc(feed.through)} UTC</small>}
      </div>
    )
  }
  if (cursor === null && !stale) return null
  return (
    <div className={stale ? 'banner stale' : 'banner replay'} role="status">
      {stale ? <Radio /> : <LockKeyhole />}
      <span>
        {stale
          ? 'Connection lost. Data is stale and order entry is paused.'
          : 'Read-only replay · Account and quotes are frozen at the selected event.'}
      </span>
      {cursor !== null && <button onClick={resume}>Return to workbench</button>}
    </div>
  )
}
