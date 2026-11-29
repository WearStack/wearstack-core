import { expect, test, type APIRequestContext, type BrowserContext, type Page } from '@playwright/test'
import { randomUUID } from 'node:crypto'

/**
 * Phase 7 in a real browser: stock intelligence reports, expenses and profit and loss, loyalty
 * points at the till, customer segments and consent-first campaigns.
 * Runs after 01-04 (it reuses their owner and the "Classic Cotton Shirt" product).
 */
const PROD = !!process.env.E2E_PROD
const API = process.env.API_URL ?? (PROD ? 'http://localhost:8081/api' : 'http://localhost:8010')
const OWNER = { email: 'demo@example.com', password: 'demo-password-1' }
const money = (n: number) => `₹${n.toLocaleString('en-IN', { minimumFractionDigits: 2 })}`

test.describe.serial('insights, expenses, loyalty and campaigns', () => {
  let ctx: BrowserContext
  let page: Page
  let api: APIRequestContext
  let headers: Record<string, string>
  let storeId = ''
  let variantId = ''
  let barcode = ''
  let price = 0
  let customerId = ''

  const get = async (path: string) => (await (await api.get(`${API}${path}`, { headers })).json()) as never
  const post = async (path: string, data: object) => {
    const res = await api.post(`${API}${path}`, { headers, data })
    expect(res.ok(), await res.text()).toBeTruthy()
    return (await res.json()) as never
  }
  const nav = (name: string) => page.getByRole('link', { name, exact: true }).click()
  const balance = async () =>
    ((await get(`/customers/${customerId}/loyalty`)) as { balance: number }).balance

  test.beforeAll(async ({ browser }) => {
    ctx = await browser.newContext()
    page = await ctx.newPage()
    const apiCtx = await browser.newContext() // its own cookies, so the page's sign-in is unaffected
    api = apiCtx.request
    const login = await api.post(`${API}/auth/login`, { data: OWNER })
    headers = { Authorization: `Bearer ${(await login.json()).access_token}` }
    storeId = ((await get('/stores')) as { id: string }[])[0].id
    const rows = (await get(`/inventory?store_id=${storeId}`)) as {
      variant_id: string
      sku: string
      barcode: string
      quantity: number
    }[]
    const row = rows.find((r) => /^CLA-L-/.test(r.sku))!
    variantId = row.variant_id
    barcode = row.barcode
    if (row.quantity < 6)
      await post('/inventory/movements', {
        store_id: storeId,
        variant_id: variantId,
        kind: 'adjustment',
        quantity: 6 - row.quantity,
        reason: 'Test setup',
      })
    const hit = ((await get(`/variants/lookup?q=${row.sku}&store_id=${storeId}`)) as { selling_price: string }[])[0]
    price = Number(hit.selling_price)
    customerId = ((await post('/customers', {
      name: 'Kavya Rao',
      phone: '9123400001',
      marketing_consent: true,
    })) as { id: string }).id
    // Two shirts bought earlier: earns floor(2 x price / 100) points.
    await post('/sales', {
      idempotency_key: randomUUID(),
      store_id: storeId,
      customer_id: customerId,
      items: [{ variant_id: variantId, quantity: 2 }],
      payments: [{ method: 'cash', amount: (price * 2).toFixed(2) }],
    })

    await page.goto('/login')
    await page.getByLabel('Email address').fill(OWNER.email)
    await page.getByLabel('Password').fill(OWNER.password)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()
  })
  test.afterAll(async () => ctx.close())

  test('stock intelligence: ageing, dead stock, size and colour, and reorder suggestions', async () => {
    await nav('Reports')
    await page.getByRole('tab', { name: 'Stock ageing' }).click()
    await expect(page.getByText('0-30 days').first()).toBeVisible()
    await expect(page.getByRole('columnheader', { name: 'Age (days)' })).toBeVisible()
    await expect(page.getByText('From', { exact: true })).toHaveCount(0) // an "as of now" report

    await page.getByRole('tab', { name: 'Dead stock' }).click()
    await page.getByLabel('Days without a sale').selectOption('30')
    await expect(page.getByRole('status').filter({ hasText: 'with no sale for 30+ days' })).toBeVisible()

    await page.getByRole('tab', { name: 'Size & colour' }).click()
    await expect(page.getByRole('columnheader', { name: 'Net units sold' })).toBeVisible()
    await expect(page.getByRole('cell', { name: 'Size', exact: true }).first()).toBeVisible()

    await page.getByRole('tab', { name: 'Reorder' }).click()
    await page.getByLabel('Days of cover').selectOption('90')
    await expect(page.getByRole('columnheader', { name: 'Suggested order' })).toBeVisible()
    await expect(page.getByText(/does not know about seasons/)).toBeVisible()
    // Downloads work for the new reports too.
    const [csv] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('button', { name: 'Download CSV' }).click(),
    ])
    expect(csv.suggestedFilename()).toMatch(/^reorder\.csv$/)
  })

  test('expenses can be recorded and voided, and feed the profit and loss report', async () => {
    await nav('Expenses')
    await page.getByLabel('Expense amount').fill('5000')
    await page.getByLabel('Expense description').fill('December rent')
    await page.getByRole('button', { name: 'Record expense' }).click()
    await expect(page.getByRole('cell', { name: 'December rent' })).toBeVisible()
    await expect(page.getByTestId('expense-total')).toHaveText(money(5000))

    // A mistake is voided with a reason, never edited.
    await page.getByRole('button', { name: /Void expense Rent/ }).click()
    await expect(page.getByRole('button', { name: 'Confirm void' })).toBeDisabled()
    await page.getByLabel('Reason for voiding').fill('Entered twice')
    await page.getByRole('button', { name: 'Confirm void' }).click()
    await expect(page.getByTestId('expense-total')).toHaveText(money(0))
    await page.getByLabel('Show voided').check()
    await expect(page.getByText('Voided by Demo Owner: Entered twice')).toBeVisible()
    await page.getByLabel('Show voided').uncheck()

    await page.getByLabel('Expense category').selectOption({ label: 'Electricity, water, internet' })
    await page.getByLabel('Expense amount').fill('2000')
    await page.getByLabel('Expense description').fill('November electricity')
    await page.getByRole('button', { name: 'Record expense' }).click()
    await expect(page.getByTestId('expense-total')).toHaveText(money(2000))

    await nav('Reports')
    await page.getByRole('tab', { name: 'Profit & loss' }).click()
    await expect(page.getByRole('cell', { name: money(2000) }).first()).toBeVisible() // the Expenses total
    await expect(page.getByText('Net profit', { exact: true }).first()).toBeVisible()
    await expect(page.getByRole('columnheader', { name: 'Net profit' })).toBeVisible()
    await expect(page.getByText(/Electricity, water, internet ₹2,000\.00/)).toBeVisible()
  })

  test('loyalty: points show on the customer, and a manager can adjust them with a reason', async () => {
    const earned = Math.floor((price * 2) / 100)
    await nav('Customers')
    await page.getByPlaceholder('Search name or phone…').fill('Kavya')
    await page.getByRole('button', { name: 'History of Kavya Rao' }).click()
    const box = page.getByLabel('Loyalty points of Kavya Rao')
    await expect(box.getByTestId('points-balance')).toHaveText(`${earned} points`)
    await expect(box).toContainText('Earned on a sale')
    await expect(page.getByText('Agreed to receive offers', { exact: true })).toBeVisible()

    await expect(box.getByRole('button', { name: 'Adjust points' })).toBeDisabled() // needs a reason
    await box.getByLabel('Points to add or remove').fill('50')
    await box.getByLabel('Reason for the adjustment').fill('Welcome gift')
    await box.getByRole('button', { name: 'Adjust points' }).click()
    await expect(box.getByTestId('points-balance')).toHaveText(`${earned + 50} points`)
    await expect(box).toContainText('Adjusted by hand: Welcome gift')
  })

  test('loyalty: spending points at the till takes them off what is paid, and earns on the rest', async () => {
    const before = await balance()
    await nav('Point of Sale')
    const search = page.getByPlaceholder('Scan barcode or search name / SKU…')
    await search.fill(barcode)
    await search.press('Enter')
    await page.getByPlaceholder('Customer name or phone (optional)').fill('Kavya')
    await page.getByRole('button', { name: /Kavya Rao/ }).click()
    await expect(page.getByText(`has ${before} loyalty points`)).toBeVisible()
    await page.getByLabel('Points to spend').fill('999999') // capped at what she has
    await expect(page.getByLabel('Points to spend')).toHaveValue(String(Math.min(before, Math.floor(price))))
    await page.getByLabel('Points to spend').fill('10')
    await expect(page.getByText(/10 points take ₹10\.00 off/)).toBeVisible()
    await page.getByRole('button', { name: '+ CASH' }).click()
    await expect(page.getByLabel('cash amount')).toHaveValue((price - 10).toFixed(2)) // only the rest
    await page.getByRole('button', { name: 'Complete sale' }).click()
    await expect(page.getByText(/Sale complete · MAIN\/\d\d-\d\d\/\d+/)).toBeVisible()
    // Spent 10, then earned on the money actually paid.
    expect(await balance()).toBe(before - 10 + Math.floor((price - 10) / 100))
  })

  test('segments group customers by how they buy', async () => {
    await nav('Customers')
    await page.getByRole('tab', { name: 'Segments' }).click()
    await expect(page.getByRole('button', { name: /Segment High value/ })).toBeVisible()
    await page.getByRole('button', { name: /Segment Repeat customers/ }).click()
    // Kavya has now bought twice, recently.
    await expect(page.getByRole('cell', { name: 'Kavya Rao' })).toBeVisible()
    await expect(page.getByText(/Bought 2\+ times and bought in the last 90 days/)).toBeVisible()
  })

  test('campaigns only reach customers who agreed, with the message ready for WhatsApp', async () => {
    await nav('Campaigns')
    await page.getByLabel('Campaign name').fill('Thank you')
    await page.getByLabel('Segment').selectOption('repeat')
    await expect(page.getByRole('status').filter({ hasText: 'have agreed to receive offers' })).toBeVisible()
    await expect(page.getByText('Reply STOP to stop receiving our offers.').first()).toBeVisible()
    await page.getByRole('button', { name: 'Prepare messages' }).click()

    const detail = page.getByLabel('Campaign Thank you', { exact: true })
    await expect(detail).toBeVisible()
    await expect(detail.getByRole('cell', { name: 'Kavya Rao', exact: true })).toBeVisible()
    await expect(detail).toContainText(/without consent/)
    const link = detail.getByRole('link', { name: 'Open WhatsApp for Kavya Rao' })
    await expect(link).toHaveAttribute('href', /^https:\/\/wa\.me\/919123400001\?text=/)
    expect(decodeURIComponent((await link.getAttribute('href'))!)).toContain('Hi Kavya,')

    await detail.getByRole('button', { name: 'Mark Kavya Rao as sent' }).click()
    await expect(detail.getByText(/^Sent /)).toBeVisible()
    await expect(detail).toContainText('1 of 1 sent')
  })

  test('someone who asks to stop is no longer offered campaigns', async () => {
    await nav('Customers')
    await page.getByPlaceholder('Search name or phone…').fill('Kavya')
    await page.getByRole('button', { name: 'History of Kavya Rao' }).click()
    await page.getByRole('button', { name: 'Record that they asked to stop' }).click()
    await expect(page.getByText('Does not receive offers', { exact: true })).toBeVisible()

    await nav('Campaigns')
    await page.getByLabel('Campaign name').fill('Again')
    await page.getByLabel('Segment').selectOption('repeat')
    // Nobody left in this segment has agreed: nothing can be prepared.
    await expect(page.getByRole('status').filter({ hasText: /^0 of \d+ in this segment/ })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Prepare messages' })).toBeDisabled()
    await page.getByRole('button', { name: 'Open campaign Thank you' }).click()
    await expect(page.getByLabel('Campaign Thank you', { exact: true })).toContainText('Opted out')
  })
})
