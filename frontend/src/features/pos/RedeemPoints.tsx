import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import { toPaise } from '@/lib/money'
import type { Loyalty } from '@/lib/types'
import { maxRedeemable } from './redeemRules'

/** "Spend points" for the customer on this sale. Online only: the balance lives on the server. */
export function RedeemPoints({
  customerId,
  customerName,
  total,
  points,
  onChange,
  onRate,
}: {
  customerId: string
  customerName: string
  total: string | undefined
  points: number
  onChange: (points: number) => void
  onRate: (ratePaise: number) => void
}) {
  const loyalty = useQuery({
    queryKey: ['loyalty', customerId],
    queryFn: () => api<Loyalty>(`/customers/${customerId}/loyalty`),
  })
  const data = loyalty.data
  const rateNow = data ? (toPaise(data.rupees_per_point) ?? 0) : 0
  useEffect(() => {
    if (rateNow > 0) onRate(rateNow)
  }, [rateNow, onRate])
  if (!data || data.balance <= 0) return null
  const rate = toPaise(data.rupees_per_point) ?? 0
  const totalPaise = total ? (toPaise(total) ?? 0) : 0
  const max = maxRedeemable(data.balance, totalPaise, rate)
  const clamp = (n: number) => (Number.isInteger(n) && n > 0 ? Math.min(n, max) : 0)

  return (
    <div className="rounded-xl border border-ws-line bg-white p-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>
          <b className="text-ws-ink">{customerName}</b> has <b>{data.balance}</b> loyalty points (
          {formatMoney(data.balance_value)})
        </span>
        <label className="flex items-center gap-2">
          <span className="text-xs text-ws-muted">Spend</span>
          <Input
            className="w-24"
            inputMode="numeric"
            aria-label="Points to spend"
            value={points || ''}
            placeholder="0"
            onChange={(e) => onChange(clamp(Number(e.target.value)))}
          />
          <button
            type="button"
            className="text-xs text-ws-blue underline"
            disabled={max === 0}
            onClick={() => onChange(max)}
          >
            Use the most
          </button>
        </label>
      </div>
      {points > 0 && (
        <p className="mt-2 text-xs text-ws-muted" role="status">
          {points} points take {formatMoney((points * rate) / 100)} off what is paid. Points are not
          earned on the part paid with points.
        </p>
      )}
    </div>
  )
}
