import { describe, expect, it } from 'vitest'
import { maxRedeemable, pointsToPaise } from './redeemRules'

describe('redeeming points', () => {
  it('never allows more than the balance or more than the sale is worth', () => {
    expect(maxRedeemable(12, 129900, 100)).toBe(12) // has 12, sale is worth 1299
    expect(maxRedeemable(5000, 129900, 100)).toBe(1299) // capped by the sale total
    expect(maxRedeemable(0, 129900, 100)).toBe(0)
    expect(maxRedeemable(10, 0, 100)).toBe(0)
    expect(maxRedeemable(10, 129900, 0)).toBe(0)
  })

  it('values points in paise without rounding errors', () => {
    expect(pointsToPaise(5, 100)).toBe(500)
    expect(pointsToPaise(7, 50)).toBe(350) // half a rupee per point
  })
})
