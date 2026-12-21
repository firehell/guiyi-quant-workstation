// Render the public daily table in an ephemeral, sandboxed browser. No user profile.
import { chromium } from '@playwright/test'

const url = 'https://www.100ppi.com/sf/'
const browser = await chromium.launch({ channel: 'chrome', headless: true, chromiumSandbox: true, timeout: 6000 })
try {
  const context = await browser.newContext({ acceptDownloads: false, serviceWorkers: 'block' })
  await context.route('**/*', route => {
    const request = route.request()
    const target = new URL(request.url())
    if (target.origin === 'https://www.100ppi.com' && request.method() === 'GET'
        && (request.resourceType() === 'script' || (request.resourceType() === 'document' && target.pathname === '/sf/'))) {
      return route.continue()
    }
    return route.abort()
  })
  const page = await context.newPage()
  await page.goto(url, { waitUntil: 'commit', timeout: 8000 })
  await page.getByText('最近合约', { exact: true }).first().waitFor({ state: 'attached', timeout: 10000 })
  await page.waitForLoadState('domcontentloaded', { timeout: 4000 })
  await page.getByText('多晶硅', { exact: true }).first().waitFor({ state: 'attached', timeout: 2000 })
  if (page.url() !== url) throw new Error('Unexpected publication location')
  const html = await page.content()
  if (Buffer.byteLength(html) > 1_000_000) throw new Error('Oversized publication')
  process.stdout.write(html)
} finally {
  await browser.close()
}
