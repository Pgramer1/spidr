import { expect, test } from '@playwright/test'

test('replay: live page fills, an alert opens with contributions and a graph', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('mode')).toContainText('replay')
  const firstAlert = page.getByTestId('alert-feed').getByRole('link').first()
  await expect(firstAlert).toBeVisible({ timeout: 20_000 }) // replay emits alerts on its 1 s ticks
  await expect(page.getByText('Throughput', { exact: true })).toBeVisible()
  await firstAlert.click()
  await expect(page).toHaveURL(/#\/alerts\/\d+/)
  await expect(page.getByTestId('contributions')).toBeVisible()
  await expect(page.getByTestId('graph').locator('canvas').first()).toBeVisible()
})

test('replay: rings list and a ring graph', async ({ page }) => {
  await page.goto('/#/rings')
  const firstRing = page.getByTestId('ring-list').getByRole('link').first()
  await expect(firstRing).toBeVisible({ timeout: 30_000 })
  await firstRing.click()
  await expect(page.getByTestId('graph').locator('canvas').first()).toBeVisible()
})

test('results page renders the offline tables', async ({ page }) => {
  await page.goto('/#/results')
  await expect(page.getByText('IBM AML HI-Small', { exact: true })).toBeVisible()
})
