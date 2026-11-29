import { describe, expect, it } from 'vitest'
import type { ReturnableLine } from '@/lib/types'
import { chosenQty, qtyIsValid, returnLines, settlement } from './returnRules'

const line = (id: string, returnable: number): ReturnableLine => ({
  sale_item_id: id,
  product_name: 'Shirt',
  variant_label: 'M',
  sku: 'S1',
  quantity_sold: 3,
  quantity_returned: 3 - returnable,
  quantity_returnable: returnable,
  unit_paid: '1299.00',
  tax_rate: '5.00',
})

describe('return quantities', () => {
  it('accepts whole numbers up to what can still be returned', () => {
    expect(chosenQty({ qty: '2', restock: true }, line('a', 3))).toBe(2)
    expect(chosenQty({ qty: '9', restock: true }, line('a', 3))).toBe(3)
    for (const bad of ['', '0', '-1', '1.5', 'abc']) {
      expect(chosenQty({ qty: bad, restock: true }, line('a', 3))).toBe(0)
    }
  })

  it('flags a quantity that is more than can be returned', () => {
    expect(qtyIsValid({ qty: '4', restock: true }, line('a', 3))).toBe(false)
    expect(qtyIsValid({ qty: '3', restock: true }, line('a', 3))).toBe(true)
    expect(qtyIsValid({ qty: '', restock: true }, line('a', 3))).toBe(true)
    expect(qtyIsValid({ qty: '1.5', restock: true }, line('a', 3))).toBe(false)
  })

  it('sends only the lines being returned, defaulting to back on the shelf', () => {
    const lines = [line('a', 3), line('b', 1), line('c', 0)]
    expect(
      returnLines(lines, { a: { qty: '2', restock: false }, b: { qty: '1', restock: true } }),
    ).toEqual([
      { sale_item_id: 'a', quantity: 2, restock: false },
      { sale_item_id: 'b', quantity: 1, restock: true },
    ])
    expect(returnLines(lines, { b: { qty: '1', restock: true } })[0].restock).toBe(true)
  })
})

describe('settlement', () => {
  it('says who pays whom', () => {
    expect(settlement('701.00')).toEqual({ direction: 'collect', paise: 70100 })
    expect(settlement('-799.00')).toEqual({ direction: 'refund', paise: 79900 })
    expect(settlement('0.00')).toEqual({ direction: 'none', paise: 0 })
    expect(settlement(undefined)).toEqual({ direction: 'none', paise: 0 })
    expect(settlement('-0.00')).toEqual({ direction: 'none', paise: 0 })
  })
})
