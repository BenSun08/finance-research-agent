import { type Page } from '@playwright/test'
import { test, expect } from './fixture'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const review = (page: Page) => button(page, 'Review order')
const balance = (page: Page) => page.locator('dl[aria-label="Account balances"]')
const shares = (page: Page) => page.locator('td[data-label="Shares"]')

test('chart controls, preview, cancel, confirm, reopen, reduce and close', async ({ page }) => {
  await expect(page.getByText('Simulation', { exact: true })).toBeVisible()
  await expect(page.getByText(/Synthetic .* UTC/)).toBeVisible()
  await expect(page.getByRole('group', { name: /1-minute bid candlesticks/ })).toBeVisible()
  await expect(page.locator('canvas').first()).toBeVisible()
  await button(page, '5m').click()
  await button(page, 'Line chart').click()
  await expect(page.getByRole('group', { name: /5-minute bid line/ })).toBeVisible()
  await button(page, 'Trades').click()
  await expect(button(page, 'Trades')).toHaveAttribute('aria-pressed', 'false')
  await expect(shares(page)).toHaveText('6')
  await expect(page.getByLabel('Protective stop', { exact: true })).toHaveAttribute('readonly', '')
  await page.getByLabel('Quantity', { exact: true }).fill('4')
  await review(page).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('6 → 10')
  await expect(dialog).toContainText('$409.04')
  await expect(dialog).toContainText('$589.96')
  await button(page, 'Cancel').click()
  await expect(shares(page)).toHaveText('6')
  await expect(balance(page)).toContainText('$999.00')
  await review(page).click()
  await button(page, 'Confirm buy').click()
  await expect(shares(page)).toHaveText('10')
  await page.reload()
  await expect(shares(page)).toHaveText('10')
  await expect(balance(page)).toContainText('$589.96')
  await button(page, 'Reduce').click()
  await expect(button(page, 'Sell')).toHaveAttribute('aria-pressed', 'true')
  await review(page).click()
  await expect(dialog).toContainText('$101.00')
  await button(page, 'Confirm sell').click()
  await expect(shares(page)).toHaveText('9')
  await button(page, 'Close').click()
  await review(page).click()
  await expect(dialog).toContainText('Removed on exit')
  await button(page, 'Confirm sell').click()
  await expect(page.getByText('No open position at this event.')).toBeVisible()
  await button(page, 'Buy').click()
  await expect(review(page)).toBeDisabled()
  await page.getByLabel('Protective stop', { exact: true }).fill('101')
  await expect(review(page)).toBeEnabled()
})

test('invalid quantity, insufficient cash and stale review fail closed', async ({
  page,
  context,
  origin,
}) => {
  const quantity = page.getByLabel('Quantity', { exact: true })
  await quantity.clear()
  await quantity.pressSequentially('1.5')
  await expect(quantity).toHaveValue('1.5')
  await expect(review(page)).toBeDisabled()
  await expect(button(page, 'Increase quantity')).toBeDisabled()
  await quantity.fill('0')
  await expect(page.getByRole('alert')).toContainText('positive whole')
  await expect(review(page)).toBeDisabled()
  await button(page, '10').click()
  await expect(page.getByRole('alert')).toContainText('settled cash')
  await expect(review(page)).toBeDisabled()
  await button(page, '2').click()
  await review(page).click()
  const other = await context.newPage()
  await other.goto(origin)
  await button(other, 'Next quote').click()
  await expect(page.getByRole('dialog')).toContainText('account changed')
  await expect(button(page, 'Confirm buy')).toBeDisabled()
  await button(page, 'Cancel').click()
  await expect(shares(page)).toHaveText('6')
  await expect(balance(page)).toContainText('$2,020.04')
})

test('a slow backward seek hides later account values and keeps the chart controls', async ({ page }) => {
  let release!: () => void
  const delayed = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/api/frame?at=50', async (route) => {
    await delayed
    await route.continue()
  })
  await button(page, '3m').click()
  await button(page, 'Line chart').click()
  await button(page, 'Replay').click()
  await expect(page.getByText('Event #170')).toBeVisible()
  await button(page, 'Buy at 14:46:00 · event 50').click()
  await expect(page.getByText('Loading event #50…')).toBeVisible()
  await expect(page.getByText('$2,018.00')).toHaveCount(0)
  await expect(page.getByText('$407.00')).toHaveCount(0)
  await expect(page.getByLabel(/Sell at/)).toHaveCount(0)
  await expect(review(page)).toHaveCount(0)
  release()
  await expect(page.getByText('Event #50')).toBeVisible()
  await expect(page.getByRole('group', { name: /3-minute bid line/ })).toBeVisible()
  await expect(balance(page)).toContainText('$1,998.90')
})

test('dragging across the tape reads only the released event', async ({ page }) => {
  // Adjacent fills at one market instant must leave the thumb draggable.
  for (const total of ['7', '8']) {
    await review(page).click()
    await button(page, 'Confirm buy').click()
    await expect(shares(page)).toHaveText(total)
  }
  const reads: string[] = []
  page.on('request', (req) => {
    if (req.url().includes('/api/frame?at=')) reads.push(req.url())
  })
  const slider = page.getByRole('slider', { name: 'Replay event' })
  const track = (await slider.boundingBox())!
  const y = track.y + track.height / 2
  await page.mouse.move(track.x + track.width - 6, y)
  await page.mouse.down()
  await page.mouse.move(track.x + 6, y, { steps: 30 })
  await page.mouse.up()
  await expect(page.getByText('Event #1', { exact: true })).toBeVisible()
  expect(reads).toHaveLength(1)
  await slider.press('ArrowRight')
  await expect(page.getByText('Event #2', { exact: true })).toBeVisible()
  await expect(page.getByText('Connected', { exact: true })).toBeVisible()
})

test('a failed recovery-key write prevents submission without locking the UI', async ({ page }) => {
  let writes = 0
  page.on('request', (req) => {
    if (req.url().endsWith('/api/confirm')) ++writes
  })
  await page.evaluate(() => {
    const save = Storage.prototype.setItem
    Storage.prototype.setItem = function () {
      Storage.prototype.setItem = save
      throw new DOMException('Storage unavailable', 'QuotaExceededError')
    }
  })
  await review(page).click()
  await button(page, 'Confirm buy').click()
  await expect(page.getByText(/Nothing submitted/)).toBeVisible()
  expect(writes).toBe(0)
  await expect(shares(page)).toHaveText('6')
  await expect(review(page)).toBeEnabled()
})

test('lost response recovers by ID with a single order POST', async ({ page }) => {
  let writes = 0
  let lookups = 0
  page.on('request', (req) => {
    if (req.url().includes('/api/receipts/order-')) lookups++
  })
  await page.route('**/api/confirm', async (route) => {
    ++writes
    const response = await route.fetch()
    expect(response.ok()).toBe(true)
    await route.abort('connectionreset')
  })
  await review(page).click()
  await button(page, 'Confirm buy').click()
  await expect(page.getByText(/Buy filled/)).toBeVisible()
  await expect(shares(page)).toHaveText('7')
  expect(writes).toBe(1)
  expect(lookups).toBe(1)
})

test('historical evidence stays frozen while another tab commits', async ({ page, context, origin }) => {
  await button(page, 'Orders').click()
  await button(page, 'View event 50').click()
  await expect(page.getByText('Read-only', { exact: true })).toBeVisible()
  await expect(page.getByText('0 → 10')).toBeVisible()
  await expect(page.getByText('Sample history')).toBeVisible()
  await expect(balance(page)).toContainText('$1,998.90')
  await expect(page.getByRole('region', { name: 'Portfolio' }).getByRole('row')).toHaveCount(2)
  await expect(review(page)).toHaveCount(0)
  await expect(button(page, 'Next quote')).toHaveCount(0)
  await page.getByText('Saved receipt').click()
  await expect(page.locator('pre')).toContainText('sample-49')
  const other = await context.newPage()
  await other.goto(origin)
  await review(other).click()
  await button(other, 'Confirm buy').click()
  await expect(shares(other)).toHaveText('7')
  await other.close()
  await expect(page.getByText('0 → 10')).toBeVisible()
  await button(page, 'First event').click()
  await expect(page.getByText('No quote observed at this event.')).toBeVisible()
  await expect(page.getByText('No orders through this event.')).toBeVisible()
  await button(page, 'Play replay').click()
  await expect(
    page.getByText('Synthetic tape', { exact: true }).or(page.getByText('Sample history', { exact: true })),
  ).toBeVisible()
  await button(page, 'Pause replay').click()
  await button(page, 'Last recorded event').click()
  await expect(page.getByText('Event #170')).toBeVisible()
  await expect(balance(page)).toContainText('$2,018.00')
  await button(page, 'Return to workbench').click()
  await button(page, 'Positions').click()
  await expect(shares(page)).toHaveText('7')
})

test('stale connection blocks orders and reconnect resynchronizes without a command', async ({
  page,
  context,
}) => {
  let commands = 0
  page.on('request', (req) => {
    if (req.url().endsWith('/api/confirm')) commands++
  })
  await expect(review(page)).toBeEnabled()
  await context.setOffline(true)
  await expect(page.getByText(/Connection lost/)).toBeVisible({ timeout: 15000 })
  await expect(review(page)).toBeDisabled()
  await expect(button(page, 'Next quote')).toBeDisabled()
  await context.setOffline(false)
  await expect(review(page)).toBeEnabled()
  expect(commands).toBe(0)
})

test('pending cash links to the sale and settlement without revealing future orders', async ({ page }) => {
  await button(page, 'Account equity').click()
  await expect(page.getByRole('dialog')).toContainText('6 shares × $102.00 bid')
  await expect(page.getByRole('dialog')).toContainText('$600.60')
  await button(page, 'View ledger event #170').click()
  await expect(page.getByText('Event #170')).toBeVisible()
  await button(page, 'Unsettled cash').click()
  await expect(page.getByRole('dialog')).toContainText('Due Jan 21, 2025')
  await button(page, 'View sale at event 128').click()
  await expect(page.getByText('Event #128')).toBeVisible()
  await expect(page.getByText('10 → 6')).toBeVisible()
  await button(page, 'Previous event').click()
  await expect(page.getByText('Event #127')).toBeVisible()
  await button(page, 'Unsettled cash').click()
  await expect(page.getByRole('dialog')).toContainText('No outstanding sales')
  await expect(button(page, 'View sale at event 128')).toHaveCount(0)
})

test('sample clock, settlement, stale mark and protective exit', async ({ page }) => {
  for (let i = 1; i <= 5; ++i) {
    await button(page, 'Next quote').click()
    await expect(page.getByText('Ledger v' + (170 + i), { exact: false })).toBeVisible()
  }
  await button(page, 'Settle cash').click()
  await expect(page.getByText('Carried bid · stale')).toBeVisible()
  await expect(review(page)).toBeDisabled()
  await expect(balance(page)).toContainText('$1,406.00')
  await button(page, 'Next quote').click()
  await expect(balance(page)).toContainText('$1,969.00')
  await expect(balance(page)).toContainText('$563.00')
  await button(page, 'Orders').click()
  await button(page, 'View event 177').click()
  await expect(page.getByText('6 → 0')).toBeVisible()
  await expect(page.getByText('Stop triggered at bid')).toBeVisible()
  await button(page, 'Buy #50').click()
  await expect(page.getByText('Event #50')).toBeVisible()
  await expect(page.getByText('0 → 10')).toBeVisible()
})

test('small screens show all controls and fit the viewport', async ({ page }) => {
  for (const width of [1440, 1140, 1024, 941, 880, 781, 768, 692, 430, 390, 360, 320]) {
    await page.setViewportSize({ width, height: 800 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
    await expect(review(page)).toBeVisible()
    await expect(shares(page)).toBeVisible()
  }
  await button(page, 'Close').click()
  await review(page).click()
  await expect(button(page, 'Confirm sell')).toBeInViewport()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
})
