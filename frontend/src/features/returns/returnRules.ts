import { fromPaise, toPaise } from '@/lib/money'
import type { ReturnableLine, ReturnReason } from '@/lib/types'

export const REASONS: { id: ReturnReason; label: string }[] = [
  { id: 'wrong_size', label: 'Wrong size' },
  { id: 'defective', label: 'Defective or damaged' },
  { id: 'not_as_described', label: 'Not as described' },
  { id: 'changed_mind', label: 'Customer changed their mind' },
  { id: 'other', label: 'Other' },
]

export interface LineChoice {
  qty: string
  /** false: the goods are damaged and do not go back on the shelf */
  restock: boolean
}

/** A whole number from 0 up to what can still be returned; anything else counts as 0. */
export function chosenQty(choice: LineChoice | undefined, line: ReturnableLine): number {
  const n = Number(choice?.qty ?? '')
  return Number.isInteger(n) && n > 0 ? Math.min(n, line.quantity_returnable) : 0
}

export const qtyIsValid = (choice: LineChoice | undefined, line: ReturnableLine) =>
  (choice?.qty ?? '') === '' ||
  (/^\d+$/.test(choice?.qty ?? '') && Number(choice?.qty) <= line.quantity_returnable)

export function returnLines(lines: ReturnableLine[], choices: Record<string, LineChoice>) {
  return lines
    .map((l) => ({
      sale_item_id: l.sale_item_id,
      quantity: chosenQty(choices[l.sale_item_id], l),
      restock: choices[l.sale_item_id]?.restock ?? true,
    }))
    .filter((l) => l.quantity > 0)
}

/** How the money settles, from the server's balance (positive: the customer pays). */
export function settlement(balanceDue: string | undefined): {
  direction: 'collect' | 'refund' | 'none'
  paise: number
} {
  if (!balanceDue) return { direction: 'none', paise: 0 }
  const negative = balanceDue.startsWith('-')
  const paise = toPaise(negative ? balanceDue.slice(1) : balanceDue) ?? 0
  if (paise === 0) return { direction: 'none', paise: 0 }
  return { direction: negative ? 'refund' : 'collect', paise }
}

export const money = (paise: number) => fromPaise(paise)
