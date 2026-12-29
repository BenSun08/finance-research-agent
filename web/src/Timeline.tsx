import { useLayoutEffect, useRef, useState } from 'react'
import { ChevronFirst, ChevronLast, Pause, Play, StepBack, StepForward } from 'lucide-react'
import type { Frame } from './api'
import { useWorkspace } from './store'
import { eventNames, utc } from './format'
import { IconButton } from './ui/controls'

export function Timeline({ frame, busy }: { frame?: Frame; busy: boolean }) {
  const { cursor, horizon, playing, speed, seek, setSpeed, setScrubbing } = useWorkspace()
  const at = cursor ?? frame?.cursor ?? 1
  const end = cursor === null ? at : horizon
  const rail = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    observer.observe(rail.current!)
    return () => observer.disconnect()
  }, [])
  // Pins are shortcuts. Keep the range thumb and neighbouring pins tappable.
  // The portfolio tables still link to each individual receipt.
  const spacing = Math.ceil((16 * (end - 1)) / Math.max(width, 1))
  let lastPin = -Infinity
  const percent = (i: number) => ((i - 1) / Math.max(end - 1, 1)) * 100 + '%'
  const current = frame?.timeline.at(-1)
  return (
    <div className="timeline" role="group" aria-label="Replay timeline">
      <div className="transport">
        <IconButton
          className="skip"
          label="First event"
          disabled={busy || at <= 1}
          onClick={() => seek(1, end)}
        >
          <ChevronFirst />
        </IconButton>
        <IconButton label="Previous event" disabled={busy || at <= 1} onClick={() => seek(at - 1, end)}>
          <StepBack />
        </IconButton>
        <IconButton
          className="play"
          label={playing ? 'Pause replay' : 'Play replay'}
          disabled={busy || end <= 1}
          onClick={() => seek(at === end ? 1 : at, end, !playing)}
        >
          {playing ? <Pause /> : <Play />}
        </IconButton>
        <IconButton label="Next event" disabled={busy || at >= end} onClick={() => seek(at + 1, end)}>
          <StepForward />
        </IconButton>
        <IconButton
          className="skip"
          label="Last recorded event"
          disabled={busy || at >= end}
          onClick={() => seek(end, end)}
        >
          <ChevronLast />
        </IconButton>
      </div>
      <button
        className="speed"
        aria-label={`Replay speed ${speed}×`}
        onClick={() => setSpeed(speed === 4 ? 1 : speed * 2)}
      >
        {speed}×
      </button>
      <div ref={rail} className="scrub">
        <div className="rail">
          <i style={{ width: percent(at) }} />
        </div>
        <input
          type="range"
          aria-label="Replay event"
          min={1}
          max={end}
          value={at}
          disabled={busy}
          onPointerDown={(event) => {
            event.currentTarget.setPointerCapture(event.pointerId)
            setScrubbing(true)
          }}
          onLostPointerCapture={() => setScrubbing(false)}
          onPointerCancel={() => setScrubbing(false)}
          onBlur={() => setScrubbing(false)}
          onChange={(event) => seek(event.currentTarget.valueAsNumber, end)}
        />
        {frame?.timeline.map((point, index) => {
          if (point.kind === 'MARK' || point.kind === 'FUND') return null
          if (Math.abs(index + 1 - at) < spacing || index - lastPin < spacing) return null
          lastPin = index
          const label = `${eventNames[point.kind]} at ${utc(point.at)} · event ${index + 1}`
          return (
            <button
              key={point.command_id}
              className={`pin ${point.kind}`}
              aria-label={label}
              title={label}
              style={{ left: percent(index + 1) }}
              onClick={() => seek(index + 1, end)}
              disabled={busy}
            />
          )
        })}
      </div>
      <div className="stamp">
        <span>
          {cursor === null ? 'Replay' : 'Event'}{' '}
          <b>
            {frame?.cursor ?? at} / {end}
          </b>
        </span>
        {current ? <time dateTime={current.at}>{utc(current.at)} UTC</time> : <span>Loading…</span>}
      </div>
    </div>
  )
}
