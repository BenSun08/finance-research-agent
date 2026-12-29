import { create } from 'zustand'
import type { Side } from './api'

export type Panel = 'Positions' | 'Orders' | 'Activity'
type Draft = { side: Side; quantity: string; stop: string }

interface Workspace {
  draft: Draft
  edit: (change: Partial<Draft>) => void
  panel: Panel
  show: (panel: Panel) => void
  cursor: number | null
  horizon: number
  playing: boolean
  scrubbing: boolean
  setScrubbing: (active: boolean) => void
  speed: number
  seek: (event: number, horizon?: number, playing?: boolean) => void
  resume: () => void
  setSpeed: (speed: number) => void
}

export const useWorkspace = create<Workspace>((set) => ({
  draft: { side: 'BUY', quantity: '1', stop: '' },
  edit: (change) => set((s) => ({ draft: { ...s.draft, ...change } })),
  panel: 'Positions',
  show: (panel) => set({ panel }),
  cursor: null,
  horizon: 0,
  playing: false,
  scrubbing: false,
  setScrubbing: (scrubbing) => set({ scrubbing, playing: false }),
  speed: 1,
  seek: (event, horizon, playing = false) =>
    set((s) => ({
      cursor: event,
      horizon: horizon ?? s.horizon,
      playing: playing && event < (horizon ?? s.horizon),
    })),
  resume: () => set({ cursor: null, horizon: 0, playing: false, scrubbing: false }),
  setSpeed: (speed) => set({ speed }),
}))
