import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  AreaSeries,
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type AutoscaleInfo,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts'
import { CandlestickChart, ChartLine, Expand, FastForward, Flag, Minimize, Radio, ShieldCheck, Wallet } from 'lucide-react'
import type { Frame } from './api'
import { day, price, signed, tone, usd, utc } from './format'
import { useWorkspace } from './store'
import { Button, Hint, IconButton, SymbolMark } from './ui/controls'
import { Timeline } from './Timeline'

const up = '#34d7a1'
const down = '#f66c80'
type Bar = { time: UTCTimestamp; open: number; high: number; low: number; close: number; value: number }

// Draw only saved bid coordinates. A sample on the minute closes the previous
// interval and starts the next. Never bridge prices between trading days.
function chartData(frame: Frame, minutes: number) {
  const bars: Bar[] = []
  const fills = new Map<string, { time: UTCTimestamp; kind: string; id: string; count: number }>()
  const interval = minutes * 60
  let anchor = 0
  let session = ''
  // Recent service samples are for display only. Preserve ledger indices for replay.
  const points = frame.timeline.map((p, i) => ({ ...p, id: i + 1 }))
  const observations = frame.recent_bids.map((p) => ({ ...p, price: null, kind: 'MARK', id: 0 }))
  const mark = frame.account.last_quote
  if (frame.monitor && mark)
    observations.push({ at: mark.observed_at, bid: mark.bid, price: null, kind: 'MARK', id: 0 })
  const ordered = [...points, ...observations].sort((a, b) => Date.parse(a.at) - Date.parse(b.at))
  ordered.forEach((p) => {
    if (!p.bid) return
    const value = Number(p.bid)
    const timestamp = Math.floor(Date.parse(p.at) / 1000)
    const newDay = p.at.slice(0, 10) !== session
    if (newDay) {
      session = p.at.slice(0, 10)
      anchor = timestamp
    }
    const index = Math.max(0, Math.ceil((timestamp - anchor) / interval) - 1)
    const time = (anchor + index * interval) as UTCTimestamp
    let bar = bars.at(-1)
    if (!bar || time !== bar.time) {
      const open = !newDay && bar ? bar.close : value
      bar = { time, open, high: open, low: open, close: value, value }
      bars.push(bar)
    }
    bar.high = Math.max(bar.high, value)
    bar.low = Math.min(bar.low, value)
    bar.close = bar.value = value
    if (p.price) {
      const key = `${time}-${p.kind}`
      const count = (fills.get(key)?.count ?? 0) + 1
      fills.set(key, { time, kind: p.kind, id: String(p.id), count })
    }
  })
  const markers: SeriesMarker<Time>[] = Array.from(fills.values(), ({ time, kind, id, count }) => {
    const buy = kind === 'BUY'
    const label = buy ? 'B' : kind === 'STOP' ? 'Stop' : 'S'
    return {
      id,
      time,
      text: count === 1 ? label : `${label} ×${count}`,
      shape: buy ? 'arrowUp' : 'arrowDown',
      position: buy ? 'belowBar' : 'aboveBar',
      color: buy ? up : down,
      size: 1,
    }
  })
  return { bars, markers }
}

interface ChartProps {
  frame?: Frame
  instrument: string
  serviceReady: boolean
  writable: boolean
  busy: boolean
  advance: () => void
}

export function Market({ frame, instrument, serviceReady, writable, busy, advance }: ChartProps) {
  const container = useRef<HTMLDivElement>(null)
  const panel = useRef<HTMLElement>(null)
  const refreshChart = useRef<(bars: Bar[], markers: SeriesMarker<Time>[]) => void>(undefined)
  const [interval, setInterval] = useState(1)
  const [candles, setCandles] = useState(true)
  const [trades, setTrades] = useState(true)
  const [full, setFull] = useState(false)
  const [hover, setHover] = useState<Bar>()
  const { bars, markers } = useMemo(
    () => (frame ? chartData(frame, interval) : { bars: [], markers: [] }),
    [frame, interval],
  )
  const quote = frame?.account.last_quote
  const iex = frame?.profile.profile === 'folio-iex-paper-v1'
  const feed = frame?.monitor
  const current = serviceReady && feed?.status === 'CURRENT'
  const hasBars = bars.length > 0
  const cursor = useWorkspace((s) => s.cursor)
  const seek = useWorkspace((s) => s.seek)
  const stop = frame?.account.stop
  const historical = cursor !== null
  const displayed = frame ? (hover ?? bars.at(-1)) : undefined
  const step = frame?.next_step
  const lastEvent = frame?.cursor

  useLayoutEffect(() => {
    const onChange = () => setFull(document.fullscreenElement === panel.current)
    document.addEventListener('fullscreenchange', onChange)
    return () => document.removeEventListener('fullscreenchange', onChange)
  }, [])

  useLayoutEffect(() => {
    if (!container.current || !hasBars) return
    const chart = createChart(container.current, {
      autoSize: false,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: '#8992a5',
        fontFamily: 'Inter Variable, sans-serif',
        fontSize: 11,
        attributionLogo: true,
      },
      grid: { vertLines: { color: '#212732' }, horzLines: { color: '#212732' } },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: '#647084', labelBackgroundColor: '#3a4559' },
        horzLine: { color: '#647084', labelBackgroundColor: '#3a4559' },
      },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.065, bottom: 0.15 }, minimumWidth: 66 },
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
        borderVisible: false,
        rightOffset: 3,
        fixLeftEdge: true,
        maxBarSpacing: 50,
      },
      handleScroll: { vertTouchDrag: false },
    })
    const series = candles
      ? chart.addSeries(CandlestickSeries, {
          upColor: up,
          downColor: down,
          wickUpColor: up,
          wickDownColor: down,
          borderVisible: false,
        })
      : chart.addSeries(AreaSeries, {
          lineColor: up,
          lineWidth: 2,
          topColor: '#34d7a13b',
          bottomColor: '#34d7a100',
        })
    const overlay = trades ? createSeriesMarkers(series, [], { autoScale: false }) : undefined
    if (trades) {
      if (stop) {
        const price = Number(stop)
        series.applyOptions({
          autoscaleInfoProvider: (original: () => AutoscaleInfo | null) => {
            const info = original()
            if (info?.priceRange) info.priceRange.minValue = Math.min(info.priceRange.minValue, price)
            return info
          },
        })
        series.createPriceLine({
          price,
          title: 'Stop',
          color: '#dba158',
          axisLabelTextColor: '#17191d',
          lineStyle: LineStyle.Dashed,
          lineWidth: 1,
        })
      }
    }
    const node = container.current
    let points: Bar[] = []
    let fills: SeriesMarker<Time>[] = []
    function fit() {
      chart.resize(node.clientWidth, node.clientHeight)
      chart.timeScale().fitContent()
    }
    refreshChart.current = (next, events) => {
      const first = !points.length
      points = next
      fills = events
      series.setData(points)
      overlay?.setMarkers(fills)
      if (first) fit()
      setHover((value) => value && points.find((p) => p.time === value.time))
    }
    const observer = new ResizeObserver(fit)
    observer.observe(node)
    chart.subscribeCrosshairMove(({ time }) => setHover(time ? points.find((b) => b.time === time) : undefined))
    chart.subscribeClick(({ hoveredInfo }) => {
      const hoveredObjectId = hoveredInfo?.objectId
      if (typeof hoveredObjectId !== 'string' || busy) return
      if (fills.some((m) => m.id === hoveredObjectId)) {
        seek(Number(hoveredObjectId), historical ? undefined : lastEvent)
      }
    })
    return () => {
      refreshChart.current = undefined
      observer.disconnect()
      chart.remove()
      setHover(undefined)
    }
  }, [hasBars, interval, candles, trades, stop, seek, lastEvent, historical, busy])

  // Reuse the canvas and viewport as the monitor supplies new observations.
  useLayoutEffect(() => {
    refreshChart.current?.(bars, markers)
  }, [bars, markers, candles, trades, stop, seek, lastEvent, historical, busy])

  return (
    <section ref={panel} aria-label="Market" className="market surface">
      <div className="instrument">
        <div className="security">
          <SymbolMark />
          <div>
            <h1>{instrument}</h1>
            <span>{iex ? 'IEX · single venue' : feed ? 'Disconnect drill' : 'Luma Systems'}</span>
          </div>
        </div>
        <div className="last-price">
          <strong>{usd(quote?.bid)}</strong>
          {frame?.change && (
            <span className={tone(frame.change)}>
              {signed(frame.change)} ({signed(frame.change_percent, '%')})
            </span>
          )}
        </div>
        <div className="spread" aria-label={iex ? 'IEX single-venue quote' : 'Synthetic quote'}>
          <div className="bid">
            Bid <b>{price(quote?.bid)}</b>
          </div>
          <div className="ask">
            Ask <b>{price(quote?.ask)}</b>
          </div>
        </div>
      </div>
      <div className="chart-tools">
        <div className="segmented" aria-label="Bar interval">
          {[1, 3, 5].map((value) => (
            <button key={value} aria-pressed={interval === value} onClick={() => setInterval(value)}>
              {value}m
            </button>
          ))}
        </div>
        <div className="style-picker">
          <IconButton label="Candlestick chart" aria-pressed={candles} onClick={() => setCandles(true)}>
            <CandlestickChart />
          </IconButton>
          <IconButton label="Line chart" aria-pressed={!candles} onClick={() => setCandles(false)}>
            <ChartLine />
          </IconButton>
        </div>
        <Hint text="Toggle fills and the stop. A grouped marker counts fills and opens the latest receipt.">
          <Button
            size="sm"
            className="trades"
            aria-label="Trades"
            aria-pressed={trades}
            onClick={() => setTrades(!trades)}
          >
            <Flag />
            <span>Trades</span>
          </Button>
        </Hint>
        <div className="grow" />
        {feed && (
          <span className={current ? 'feed-state positive' : 'feed-state carried'}>
            {current && stop ? <ShieldCheck /> : <Radio />}
            {current ? (stop ? 'Stop monitored' : 'Quotes current') : serviceReady ? 'Quotes paused' : 'Awaiting service'}
          </span>
        )}
        {!historical && !feed && (
          <Button
            className="advance"
            size="sm"
            variant="outline"
            disabled={!writable || !step}
            onClick={advance}
          >
            {step === 'SETTLE' ? <Wallet /> : <FastForward />}
            {step === 'WATCH' ? 'Next quote' : step === 'SETTLE' ? 'Settle cash' : 'End of tape'}
          </Button>
        )}
        {document.fullscreenEnabled && (
          <IconButton
            label={full ? 'Exit full screen' : 'Full screen chart'}
            onClick={() => (full ? document.exitFullscreen() : panel.current?.requestFullscreen())}
          >
            {full ? <Minimize /> : <Expand />}
          </IconButton>
        )}
      </div>
      <div className="quote-info">
        <span>
          {iex ? 'Alpaca IEX' : 'Synthetic'} · {quote ? `${day(quote.observed_at)} · ${utc(quote.observed_at)} UTC` : 'No quote'}
        </span>
        {quote?.sizes && <span>Bid / ask size · {quote.sizes.bid} / {quote.sizes.ask} shares</span>}
        {displayed && (
          <span className="ohlc" aria-label="Bid bar">
            {(['open', 'high', 'low', 'close'] as const).map((field) => (
              <span key={field}>
                {field[0].toUpperCase()} <b>{displayed[field].toFixed(2)}</b>
              </span>
            ))}
          </span>
        )}
        {frame?.quote_status === 'CARRIED' && <b className="carried">Carried bid · stale</b>}
        {frame?.quote_status === 'STALE' && <b className="carried">Stale quote</b>}
      </div>
      <div className="plot">
        <div
          ref={container}
          className="canvas"
          role="group"
          aria-label={`${instrument} ${interval}-minute bid ${candles ? 'candlesticks' : 'line'}`}
        />
        {!bars.length && (
          <div className="empty">{frame ? 'No quote observed at this event.' : 'Reading saved quotes…'}</div>
        )}
      </div>
      <Timeline frame={frame} busy={busy} />
    </section>
  )
}
