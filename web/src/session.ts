import { useCallback, useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, RequestError, type Frame, type Receipt, type Update } from './api'
import { useWorkspace } from './store'
import { eventNames, shareCount, usd } from './format'

const current = { queryKey: ['current'], queryFn: api.current }
const recoveryKey = 'folio.pending'
export type Connection = 'Syncing' | 'Connected' | 'Stale'

function readPending() {
  try {
    return sessionStorage.getItem(recoveryKey)
  } catch {
    // Browsers may permit the loopback cookie but deny tab storage.
    return null
  }
}

function useFeed() {
  const client = useQueryClient()
  const [status, setStatus] = useState<Connection>('Syncing')
  const live = useQuery(current)
  useEffect(() => {
    let disposed = false
    let socket: WebSocket
    let retry: number
    let watchdog: number
    function open() {
      let synced = false
      const ws = new WebSocket('ws://' + location.host + '/api/updates')
      socket = ws
      function armTimeout() {
        window.clearTimeout(watchdog)
        watchdog = window.setTimeout(() => {
          setStatus('Stale')
          ws.close()
        }, 7000)
      }
      armTimeout()
      ws.onmessage = async (message) => {
        if (disposed || ws !== socket) return
        let update: Update
        try {
          update = JSON.parse(message.data)
        } catch {
          ws.close()
          return
        }
        if (update.health !== 'OK' || !Number.isInteger(update.cursor)) {
          ws.close()
          return
        }
        armTimeout()
        const cached = client.getQueryData<Frame>(current.queryKey)
        const healthy = client.getQueryState(current.queryKey)?.status === 'success'
        if (
          synced &&
          cached &&
          healthy &&
          update.cursor === cached.cursor &&
          update.version === cached.account.version &&
          update.monitor?.status === cached.monitor?.status &&
          update.monitor?.reason === cached.monitor?.reason &&
          update.monitor?.through === cached.monitor?.through &&
          update.quote?.submicro_ns === cached.account.last_quote?.submicro_ns
        )
          return
        // A socket notification never supplies a balance or enables orders by itself.
        const gap = cached && update.cursor > cached.cursor + 1
        if (!synced || !cached || !healthy || update.cursor !== cached.cursor || update.monitor?.reason)
          setStatus((prior) => (gap || prior === 'Stale' ? 'Stale' : 'Syncing'))
        try {
          const frame = await client.fetchQuery({ ...current, staleTime: 0 })
          if (disposed || ws !== socket || ws.readyState !== WebSocket.OPEN) return
          synced = frame.cursor >= update.cursor && frame.account.version >= update.version
          setStatus(synced ? 'Connected' : 'Stale')
        } catch {
          ws.close()
        }
      }
      ws.onclose = () => {
        if (disposed || ws !== socket) return
        window.clearTimeout(watchdog)
        setStatus('Stale')
        retry = window.setTimeout(async () => {
          // Renew the same-origin HttpOnly cookie if the local process restarted.
          await fetch('/', { cache: 'no-store', signal: AbortSignal.timeout(4000) }).catch(() => {})
          if (!disposed) open()
        }, 1500)
      }
    }
    open()
    return () => {
      disposed = true
      window.clearTimeout(watchdog)
      window.clearTimeout(retry)
      socket.close()
    }
  }, [client])
  const connection: Connection = live.isError ? 'Stale' : status
  return { live, connection, connected: connection === 'Connected' && !live.isFetching }
}

export type Notice = { text: string; error?: boolean }

function onReceipt(receipt: Receipt): Notice {
  if (receipt.reason) return { text: new RequestError(receipt.reason, 409).message, error: true }
  if (receipt.fill) {
    useWorkspace.getState().edit({ side: 'BUY', quantity: '1', stop: '' })
    return {
      text: `${eventNames[receipt.kind]} filled · ${shareCount(receipt.fill.quantity)} at ${usd(receipt.fill.price)}`,
    }
  }
  return { text: receipt.kind === 'SETTLE' ? 'Sale proceeds settled.' : 'Synthetic quote advanced.' }
}

export function useSession() {
  const { live, connected, connection } = useFeed()
  const client = useQueryClient()
  const { cursor, playing, scrubbing, speed, seek } = useWorkspace()
  const [pending, setPending] = useState(readPending)
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const [notice, setNotice] = useState<Notice | null>(null)
  const history = useQuery({
    queryKey: ['replay', cursor],
    queryFn: ({ signal }) => api.replay(cursor!, signal),
    // A pointer drag may cross the whole tape in one gesture. Only the
    // released cursor needs a verified read. Keyboard steps remain immediate.
    enabled: cursor !== null && !scrubbing,
    staleTime: Infinity,
    // During forward playback keep only a previously verified prefix on screen.
    // A backwards seek must remove every value from beyond the new cutoff.
    placeholderData: (previous) =>
      previous?.historical && cursor !== null && previous.cursor < cursor ? previous : undefined,
  })
  const deadline = live.data?.expiresAt
  const [expired, setExpired] = useState<number>()
  useEffect(() => {
    if (deadline == null) return
    const timer = window.setTimeout(() => setExpired(deadline), Math.max(0, deadline - performance.now()))
    return () => window.clearTimeout(timer)
  }, [deadline])
  const data = live.data
  const base: Frame | undefined =
    data?.monitor && deadline != null && (deadline === expired || performance.now() >= deadline)
      ? { ...data, quote_status: 'STALE', monitor: { ...data.monitor, status: 'STALE', reason: 'STALE_QUOTE' } }
      : data
  const frame = cursor === null ? base : history.data
  const recovery = useQuery({
    queryKey: ['receipt', pending],
    queryFn: () => api.receipt(pending!),
    enabled: !!pending && connected,
  })
  const clearPending = useCallback(() => {
    try {
      sessionStorage.removeItem(recoveryKey)
    } catch {
      // A leftover key can only cause another read of the same receipt.
    }
    setPending(null)
  }, [])
  useEffect(() => {
    if (pending && recovery.data) {
      setNotice(onReceipt(recovery.data))
      clearPending()
      void client.invalidateQueries({ queryKey: current.queryKey })
    }
  }, [pending, recovery.data, client, clearPending])

  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(null), notice.error ? 8000 : 3400)
    return () => window.clearTimeout(timer)
  }, [notice])

  useEffect(() => {
    if (!playing || cursor === null || history.isFetching || history.isError || frame?.cursor !== cursor)
      return
    const timer = window.setTimeout(() => seek(cursor + 1, undefined, true), 800 / speed)
    return () => window.clearTimeout(timer)
  }, [cursor, frame, history.isFetching, history.isError, playing, speed, seek])

  const writable = connected && !busy && !pending && cursor === null && !!frame && !frame.at_capacity &&
    (!frame.monitor || frame.monitor.status === 'CURRENT')
  async function send(id: string, action: () => Promise<Receipt>) {
    if (!writable || lock.current) return
    try {
      sessionStorage.setItem(recoveryKey, id)
    } catch {
      setNotice({ text: 'Cannot save the receipt ID in this tab. Nothing submitted.', error: true })
      return
    }
    lock.current = true
    setBusy(true)
    try {
      const receipt = await action()
      setNotice(onReceipt(receipt))
      clearPending()
    } catch (error) {
      if (error instanceof RequestError && error.status < 500) {
        setNotice({ text: error.message, error: true })
        clearPending()
      } else {
        // The write may have committed. Recover by ID and never re-POST.
        setPending(id)
      }
    } finally {
      await client.invalidateQueries({ queryKey: current.queryKey })
      lock.current = false
      setBusy(false)
    }
  }

  return {
    frame,
    base,
    connected,
    connection,
    writable,
    busy,
    notice,
    pending,
    clearPending,
    recovery,
    loading: cursor === null ? live.isLoading : scrubbing || history.isFetching,
    error: cursor === null ? live.error : history.error,
    dismiss: () => setNotice(null),
    confirm: (id: string) => send(id, () => api.confirm(id)),
    advance: () => {
      if (!frame?.next_step) return
      const id = 'step-' + crypto.randomUUID().replaceAll('-', '')
      return send(id, () => api.advance(id, frame.account.version))
    },
  }
}
