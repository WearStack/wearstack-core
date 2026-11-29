import { expect, test, type APIRequestContext, type BrowserContext, type Page } from '@playwright/test'
import { randomUUID } from 'node:crypto'

/**
 * Returns, exchanges, credit notes, the cash register and customer history, in a real browser.
 * Runs after 01-03 (it reuses their owner and the "Classic Cotton Shirt" product).
 */
const PROD = !!process.env.E2E_PROD
const API = process.env.API_URL ?? (PROD ? 'http://localhost:8081/api' : 'http://localhost:8010')
const OWNER = { email: 'demo@example.com', password: 'demo-password-1' }
const money = (n: number) => `₹${n.toLocaleString('en-IN', { minimumFractionDigits: 2 })}`

interface Shirt {
  variantId: string
  sku: string
  price: number
}

test.describe.serial('returns, exchanges and the cash register', () => {
  let ctx: BrowserContext
  let page: Page
  let api: APIRequestContext
  let headers: Record<string, string>
  let storeId = ''
  let m: Shirt
  let l: Shirt
  let customerId = ''
  let firstInvoice = ''
  let firstSaleId = ''

  const get = async (path: string) => (await (await api.get(`${API}${path}`, { headers })).json()) as never
  const post = async (path: string, data: object) => {
    const res = await api.post(`${API}${path}`, { headers, data })
    expect(res.ok(), await res.text()).toBeTruthy()
    return (await res.json()) as never
  }
  const stock = async (variantId: string) => {
    const rows = (await get(`/inventory?store_id=${storeId}`)) as { variant_id: string; quantity: number }[]
    return rows.find((r) => r.variant_id === variantId)!.quantity
  }
  const sell = async (variantId: string, qty: number, price: number) => {
    const sale = (await post('/sales', {
      idempotency_key: randomUUID(),
      store_id: storeId,
      customer_id: customerId,
      items: [{ variant_id: variantId, quantity: qty }],
      payments: [{ method: 'cash', amount: (price * qty).toFixed(2) }],
    })) as { id: string; invoice_number: string }
    return sale
  }
  const nav = (name: string) => page.getByRole('link', { name, exact: true }).click()

  test.beforeAll(async ({ browser }) => {
    ctx = await browser.newContext()
    page = await ctx.newPage()
    // A separate context for API calls: logging in through the page's own context would set the
    // session cookie and the sign-in page would redirect away.
    const apiCtx = await browser.newContext()
    api = apiCtx.request
    const login = await api.post(`${API}/auth/login`, { data: OWNER })
    headers = { Authorization: `Bearer ${(await login.json()).access_token}` }
    storeId = ((await get('/stores')) as { id: string }[])[0].id
    const rows = (await get(`/variants/lookup?q=Classic&store_id=${storeId}`)) as {
      variant_id: string
      sku: string
      size: string
      selling_price: string
    }[]
    const pick = (size: string): Shirt => {
      const r = rows.find((x) => x.size === size)!
      return { variantId: r.variant_id, sku: r.sku, price: Number(r.selling_price) }
    }
    m = pick('M')
    l = pick('L')
    for (const v of [m, l]) {
      const have = await stock(v.variantId)
      if (have < 10)
        await post('/inventory/movements', {
          store_id: storeId,
          variant_id: v.variantId,
          kind: 'adjustment',
          quantity: 10 - have,
          reason: 'Test setup',
        })
    }
    customerId = ((await post('/customers', { name: 'Meera Iyer', phone: '9123456780' })) as { id: string }).id
    const sale = await sell(m.variantId, 2, m.price)
    firstInvoice = sale.invoice_number
    firstSaleId = sale.id

    await page.goto('/login')
    await page.getByLabel('Email address').fill(OWNER.email)
    await page.getByLabel('Password').fill(OWNER.password)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()
  })
  test.afterAll(async () => ctx.close())

  test('the register opens with a float and records cash in and out', async () => {
    await nav('Register')
    await expect(page.getByText('The register is closed')).toBeVisible()
    await page.getByLabel('Opening float (cash in the drawer)').fill('10000')
    await page.getByRole('button', { name: 'Open register' }).click()
    await expect(page.getByText('Expected in drawer')).toBeVisible()
    await expect(page.getByText(money(10000)).first()).toBeVisible()
    // The sale made before opening is not part of this shift.
    await page.getByLabel('Cash amount').fill('500')
    await page.getByLabel('Cash reason').fill('Change float')
    await page.getByRole('button', { name: 'Record pay in' }).click()
    await expect(page.getByText('In: Change float')).toBeVisible()
    await page.getByRole('button', { name: 'Pay out', exact: true }).click()
    await page.getByLabel('Cash amount').fill('200')
    await page.getByLabel('Cash reason').fill('Paid the courier')
    await page.getByRole('button', { name: 'Record pay out' }).click()
    await expect(page.getByText('Out: Paid the courier')).toBeVisible()
    await expect(page.getByText(money(10300)).first()).toBeVisible() // 10000 + 500 - 200
    // Paying out more than is in the drawer is refused.
    await page.getByLabel('Cash amount').fill('99999')
    await page.getByLabel('Cash reason').fill('Too much')
    await page.getByRole('button', { name: 'Record pay out' }).click()
    await expect(page.getByText('not that much cash')).toBeVisible()
  })

  test('returning one of two items refunds the price paid and restocks it', async () => {
    const before = await stock(m.variantId)
    await nav('Returns')
    await page.getByLabel('Find a sale').fill(firstInvoice)
    await expect(page.getByText('2 items can be returned')).toBeVisible()
    await page.getByRole('button', { name: `Return items from ${firstInvoice}` }).click()
    await page.getByLabel(/Return quantity of Classic/).fill('3') // more than were bought
    await expect(page.getByLabel(/Return quantity of Classic/)).toHaveAttribute('aria-invalid', 'true')
    await page.getByLabel(/Return quantity of Classic/).fill('1')
    await expect(page.getByTestId('credit-total')).toHaveText(money(m.price))
    await expect(page.getByTestId('balance')).toHaveText(money(m.price))
    await expect(page.getByRole('button', { name: 'Complete return' })).toBeDisabled() // refund not yet entered
    await page.getByRole('button', { name: '+ CASH' }).click()
    await page.getByLabel('Reason').selectOption({ label: 'Wrong size' })
    await page.getByRole('button', { name: 'Complete return' }).click()

    const done = page.getByRole('status').filter({ hasText: 'Return complete' })
    await expect(done).toContainText(/credit note C[A-Z0-9]+\/\d{4}\/00001/)
    await expect(done).toContainText(`against invoice ${firstInvoice}`.replace('against ', ''))
    await expect(done.getByRole('link', { name: 'Open credit note (PDF)' })).toBeVisible()
    expect(await stock(m.variantId)).toBe(before + 1)
  })

  test('the rest can be returned damaged, and then nothing is left to return', async () => {
    const before = await stock(m.variantId)
    await page.getByLabel('Find a sale').fill(firstInvoice)
    await expect(page.getByText('1 item can be returned')).toBeVisible()
    await page.getByRole('button', { name: `Return items from ${firstInvoice}` }).click()
    await expect(page.getByText('1 of 2')).toBeVisible()
    await page.getByLabel(/Return quantity of Classic/).fill('1')
    await page.getByLabel('Restock').uncheck()
    await expect(page.getByText('Damaged: not restocked')).toBeVisible()
    await page.getByLabel('Reason').selectOption({ label: 'Defective or damaged' })
    await page.getByRole('button', { name: '+ CASH' }).click()
    await page.getByRole('button', { name: 'Complete return' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Return complete' })).toContainText('00002')
    expect(await stock(m.variantId)).toBe(before) // damaged goods stay off the shelf

    await page.getByLabel('Find a sale').fill(firstInvoice)
    await expect(page.getByText('fully returned')).toBeVisible()
    await expect(page.getByRole('button', { name: `Return items from ${firstInvoice}` })).toBeDisabled()
  })

  test('an exchange for the same price settles with nothing to pay and issues a new invoice', async () => {
    const sale = await sell(m.variantId, 1, m.price)
    const mBefore = await stock(m.variantId)
    const lBefore = await stock(l.variantId)
    await page.getByLabel('Find a sale').fill(sale.invoice_number)
    await page.getByRole('button', { name: `Return items from ${sale.invoice_number}` }).click()
    await page.getByLabel(/Return quantity of Classic/).fill('1')
    await page.getByLabel('Reason').selectOption({ label: 'Wrong size' })
    await page.getByLabel('This is an exchange: the customer takes other goods instead').check()
    await page.getByLabel('Search replacement').fill(l.sku)
    await page.getByRole('button', { name: /^Add Classic/ }).click()
    await expect(page.getByTestId('balance')).toHaveText('—')
    await expect(page.getByText('Nothing to pay or refund')).toBeVisible()
    await page.getByRole('button', { name: 'Complete exchange' }).click()
    const done = page.getByRole('status').filter({ hasText: 'Exchange complete' })
    await expect(done).toContainText(/new invoice [A-Z0-9]+\/\d\d-\d\d\/\d+/)
    expect(await stock(m.variantId)).toBe(mBefore + 1)
    expect(await stock(l.variantId)).toBe(lBefore - 1)
  })

  test('the credit note PDF and the customer history show the returns', async () => {
    const list = (await get(`/returns?store_id=${storeId}`)) as { id: string; credit_note_number: string }[]
    const pdf = await api.get(`${API}/returns/${list[list.length - 1].id}/credit-note.pdf`, { headers })
    expect(pdf.status()).toBe(200)
    expect((await pdf.body()).subarray(0, 4).toString()).toBe('%PDF')

    await nav('Customers')
    await page.getByPlaceholder('Search name or phone…').fill('Meera')
    await page.getByRole('button', { name: 'History of Meera Iyer' }).click()
    const panel = page.getByLabel('Purchase history of Meera Iyer')
    await expect(panel).toContainText(firstInvoice)
    await expect(panel).toContainText('2 returned')
    await expect(panel).toContainText('Credit notes')
    // Three invoices: the first sale, the one that was exchanged, and the exchange's new invoice.
    await expect(panel.getByText('Orders').locator('..')).toContainText('3')
    await expect(panel.getByText('Returned', { exact: true }).locator('..')).toContainText('₹')
  })

  test('reports are net of returns', async () => {
    await nav('Reports')
    await expect(page.getByText('Net sales').first()).toBeVisible()
    await expect(page.getByRole('columnheader', { name: 'Returns' })).toBeVisible()
    await expect(page.getByRole('columnheader', { name: 'Net sales' })).toBeVisible()
  })

  test('closing the register: the count must be explained when it does not match', async () => {
    await nav('Register')
    // 10000 + 500 - 200, plus the cash taken for the sale that was exchanged (made while the
    // drawer was open), minus the cash refunded for the two returned shirts. The first sale was
    // made before the drawer opened, so it is not part of this shift.
    const refunded = m.price * 2
    const expected = 10300 + m.price - refunded
    await expect(page.getByText(money(refunded)).first()).toBeVisible()
    await page.getByLabel('Cash counted').fill(String(expected - 10))
    await expect(page.getByRole('status').filter({ hasText: 'short' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Close register' })).toBeDisabled() // needs a note
    await page.getByLabel('Closing note').fill('Gave the wrong change')
    await page.getByRole('button', { name: 'Close register' }).click()
    await expect(page.getByText('Earlier shifts')).toBeVisible()
    await expect(page.getByRole('cell', { name: /₹10\.00 short/ })).toBeVisible()
    await expect(page.getByText('Gave the wrong change')).toBeVisible()
    await expect(page.getByText('The register is closed')).toBeVisible()
  })

  test('returns need a connection and say so', async () => {
    await nav('Returns')
    await ctx.setOffline(true)
    try {
      await expect(page.getByRole('alert').filter({ hasText: 'Returns need a connection' })).toBeVisible({
        timeout: 20_000,
      })
    } finally {
      await ctx.setOffline(false)
    }
    await expect(page.getByRole('alert').filter({ hasText: 'Returns need a connection' })).toHaveCount(0, {
      timeout: 30_000,
    })
    void firstSaleId
  })
})
