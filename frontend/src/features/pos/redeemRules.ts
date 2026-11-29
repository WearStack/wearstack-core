/** The most points that can be spent on a sale: what the customer has, and no more than the total. */
export function maxRedeemable(balance: number, totalPaise: number, ratePaise: number): number {
  if (ratePaise <= 0 || totalPaise <= 0) return 0
  return Math.max(0, Math.min(balance, Math.floor(totalPaise / ratePaise)))
}

export const pointsToPaise = (points: number, ratePaise: number) => points * ratePaise
