import { test as base, expect } from '@playwright/test'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createServer } from 'node:net'
import { resolve } from 'node:path'

// Each test owns a fresh private book and a real loopback service. Keep the
// Python offline guard active, and refuse non-local page requests.
export const test = base.extend<{ origin: string; drill: boolean }>({
  drill: [false, { option: true }],
  origin: async ({ drill }, use, testInfo) => {
    const probe = createServer()
    probe.listen(0, '127.0.0.1')
    await once(probe, 'listening')
    const address = probe.address()
    if (!address || typeof address === 'string') throw new Error('Loopback port unavailable')
    probe.close()
    await once(probe, 'close')
    const origin = 'http://127.0.0.1:' + address.port
    const server = spawn(
      process.env.FOLIO_PYTHON || '.venv/bin/python',
      [
        '-m',
        'finance_research_agent.folio.server',
        '--port',
        String(address.port),
        '--data-dir',
        testInfo.outputPath('book'),
        ...(drill ? ['--monitor-demo'] : []),
      ],
      {
        cwd: resolve('..'),
        env: {
          PATH: process.env.PATH,
          PYTHONPATH: 'tests/network_guard:src:.',
          FINANCE_RESEARCH_AGENT_OFFLINE_TESTS: '1',
        },
      },
    )
    let log = ''
    server.stderr.on('data', (data) => {
      log += data
    })
    try {
      await expect
        .poll(
          async () => {
            if (server.exitCode !== null) throw new Error(log)
            return fetch(origin)
              .then((r) => r.ok)
              .catch(() => false)
          },
          { timeout: 15000 },
        )
        .toBe(true)
      await use(origin)
    } finally {
      if (server.exitCode === null) {
        const ended = once(server, 'exit')
        server.kill('SIGTERM')
        await ended
      }
    }
  },
  page: async ({ page, context, origin, drill }, use) => {
    const errors: string[] = []
    await context.route('**/*', (route) => {
      const url = new URL(route.request().url())
      if (url.origin === origin) return route.continue()
      errors.push('External request: ' + url.origin)
      return route.abort()
    })
    page.on('pageerror', (error) => errors.push(error.message))
    await page.goto(origin)
    await expect(page.getByText(drill ? 'Service · Connected' : 'Connected', { exact: true })).toBeVisible()
    await use(page)
    expect(errors).toEqual([])
  },
})
export { expect }
