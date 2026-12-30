import { CheckCircle2, CircleAlert, LoaderCircle, X } from 'lucide-react'
import { FrameStatus, Header, Summary } from './Account'
import { Book, Evidence } from './Book'
import { Market } from './Chart'
import { OrderTicket } from './Ticket'
import { useSession } from './session'
import { useWorkspace } from './store'
import { Button } from './ui/controls'

export default function App() {
  const session = useSession()
  const { base, frame, connected, connection, busy, notice, writable, pending, recovery, loading, error } =
    session
  const { cursor, resume } = useWorkspace()
  if (!base || (error && cursor !== null)) {
    return (
      <main className="loading">
        <img src="/folio.svg" width="46" height="46" alt="Folio" />
        {error ? (
          <>
            <h1>Account unavailable</h1>
            <p>{error.message}</p>
            <Button variant="outline" onClick={() => (cursor === null ? location.reload() : resume())}>
              {cursor === null ? 'Reconnect' : 'Return to workbench'}
            </Button>
          </>
        ) : (
          <p>Reading the simulated ledger…</p>
        )}
      </main>
    )
  }
  return (
    <>
      <Header frame={base} connection={connection} busy={busy} />
      <main className="shell">
        <FrameStatus stale={connection === 'Stale'} frame={base} />
        {pending && cursor === null && (
          <div className="banner stale" role="alert">
            <CircleAlert />
            <span>
              Action status unknown.{' '}
              {recovery.isError ? recovery.error.message : 'Checking the saved receipt…'}
            </span>
            {recovery.isError && (
              <>
                <button disabled={!connected} onClick={() => recovery.refetch()}>
                  Check again
                </button>
                <button disabled={!connected} onClick={session.clearPending}>
                  Dismiss
                </button>
              </>
            )}
          </div>
        )}
        {frame ? (
          <Summary frame={frame} busy={busy} />
        ) : (
          <div className="summary pending-summary" role="status">
            Loading event #{cursor}…
          </div>
        )}
        <div className="desk" aria-busy={loading}>
          <Market
            frame={frame}
            instrument={base.profile.instrument_id}
            serviceReady={connection === 'Connected'}
            writable={writable}
            busy={busy}
            advance={session.advance}
          />
          {!frame ? (
            <aside className="empty surface">Reading the saved receipt…</aside>
          ) : frame.historical ? (
            <Evidence frame={frame} />
          ) : (
            <OrderTicket frame={frame} writable={writable} busy={busy} confirm={session.confirm} />
          )}
          {frame && <Book frame={frame} writable={writable} />}
        </div>
      </main>
      {notice && cursor === null && !busy && (
        <div role="status" className={`toast ${notice.error ? 'error' : ''}`}>
          {notice.error ? <CircleAlert /> : <CheckCircle2 />}
          {notice.text}
          <Button size="icon" aria-label="Dismiss notification" onClick={session.dismiss}>
            <X />
          </Button>
        </div>
      )}
      {busy && (
        <div role="status" className="toast">
          <LoaderCircle className="animate-spin" />
          Updating account…
        </div>
      )}
    </>
  )
}
