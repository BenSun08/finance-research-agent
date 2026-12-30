import { test, expect } from './fixture'

test.use({ drill: true })

test('quote expiry, lost feed, tab closure and a recovered stop in the local service', async ({
  page, context, origin,
}) => {
  test.setTimeout(65_000)
  const review = page.getByRole('button', { name: 'Review order' })
  await expect(page.getByText('Stop monitored')).toBeVisible()
  await expect(page.getByText('Disconnect drill')).toBeVisible()
  await expect(page.getByText('Next quote')).toHaveCount(0)
  await review.click()
  const confirm = page.getByRole('button', { name: 'Confirm buy' })
  await expect(confirm).toBeEnabled()
  await expect(confirm).toBeDisabled({ timeout: 8_000 })
  await expect(page.getByRole('dialog')).toContainText('Quote changed or expired')
  await page.getByRole('button', { name: 'Cancel' }).click()
  await page.setViewportSize({ width: 375, height: 812 })
  await expect(page.getByText('Stale quote')).toBeVisible({ timeout: 17_000 })
  await expect(review).toBeDisabled()
  await expect(page.getByRole('button', { name: 'Close', exact: true })).toBeDisabled()
  await expect(page.getByText(/Quote feed disconnected/)).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375)
  await page.close()

  // Nobody advances the tape or asks the service for prices. The next browser
  // only checks for an already persisted effect, including its economic time.
  await expect.poll(async () => {
    const receipt = await context.request.get(origin + '/api/receipts/stop-170')
    return receipt.ok()
  }, { timeout: 30_000 }).toBe(true)
  const reopened = await context.newPage()
  await reopened.goto(origin)
  await expect(reopened.getByText('Quotes current')).toBeVisible()
  await expect(reopened.getByText('No open position at this event.')).toBeVisible()
  await reopened.getByRole('button', { name: 'Orders' }).click()
  await expect(reopened.getByText('Stop exit', { exact: true })).toHaveCount(1)
  await reopened.getByRole('button', { name: 'View event 171' }).click()
  await expect(reopened.getByText('6 × $94.00')).toBeVisible()
  await expect(reopened.getByText('6 → 0')).toBeVisible()
  await expect(reopened.getByText('Recorded', { exact: true })).toBeVisible()
  await expect(reopened.getByText('Quotes current')).toHaveCount(0)
})

test('service loss suppresses live protection claims and never replays a ticket', async ({ page, context }) => {
  let confirmations = 0
  page.on('request', (request) => {
    if (request.url().endsWith('/api/confirm')) confirmations++
  })
  await expect(page.getByText('Stop monitored')).toBeVisible()
  for (const width of [1280, 941, 768, 390, 375, 360, 320]) {
    await page.setViewportSize({ width, height: 800 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
    const brand = await page.locator('.brand').boundingBox()
    const simulation = await page.locator('.simulation').boundingBox()
    expect(brand!.x + brand!.width).toBeLessThanOrEqual(simulation!.x)
  }
  await page.getByRole('button', { name: 'Simulation rules' }).click()
  await expect(page.getByRole('dialog')).toContainText('Maximum quote age')
  await expect(page.getByRole('dialog')).toContainText('Verified through')
  await page.keyboard.press('Escape')
  await context.setOffline(true)
  await expect(page.getByText(/Connection lost/)).toBeVisible({ timeout: 15000 })
  await expect(page.getByText('Stop monitored')).toHaveCount(0)
  await expect(page.getByText('Awaiting service')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Review order' })).toBeDisabled()
  await context.setOffline(false)
  await expect(page.getByText(/Connection lost/)).toHaveCount(0)
  expect(confirmations).toBe(0)
})
