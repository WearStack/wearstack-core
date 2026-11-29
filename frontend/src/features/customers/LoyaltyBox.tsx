import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import type { Loyalty } from '@/lib/types'
import { useAuthStore } from '@/stores/auth'

const KIND: Record<string, string> = {
  earn: 'Earned on a sale',
  redeem: 'Spent on a sale',
  reverse: 'Taken back (goods returned)',
  adjust: 'Adjusted by hand',
}

/** A customer's points: balance, how they changed, and (for managers) a correction with a reason. */
export function LoyaltyBox({ customerId, name }: { customerId: string; name: string }) {
  const qc = useQueryClient()
  const canAdjust = useAuthStore((s) => s.can('loyalty:manage'))
  const q = useQuery({
    queryKey: ['loyalty', customerId],
    queryFn: () => api<Loyalty>(`/customers/${customerId}/loyalty`),
  })
  const [points, setPoints] = useState('')
  const [reason, setReason] = useState('')
  const adjust = useMutation({
    mutationFn: () =>
      api<Loyalty>(`/customers/${customerId}/loyalty/adjust`, 'POST', {
        points: Number(points),
        reason: reason.trim(),
      }),
    onSuccess: () => {
      setPoints('')
      setReason('')
      void qc.invalidateQueries({ queryKey: ['loyalty', customerId] })
    },
  })
  const d = q.data
  if (!d) return null
  const n = Number(points)
  return (
    <div className="space-y-2" aria-label={`Loyalty points of ${name}`}>
      <div className="text-sm">
        <b className="text-ws-ink" data-testid="points-balance">
          {d.balance} points
        </b>{' '}
        <span className="text-ws-muted">
          ({formatMoney(d.balance_value)} to spend · earns {d.points_per_100} per ₹100)
        </span>
      </div>
      {d.entries.length > 0 && (
        <ul className="max-h-40 divide-y divide-ws-line overflow-y-auto text-xs">
          {d.entries.slice(0, 8).map((e, i) => (
            <li key={i} className="flex justify-between gap-2 py-1">
              <span>
                {KIND[e.kind]}
                {e.note && e.kind === 'adjust' ? `: ${e.note}` : ''}
                <span className="text-ws-muted">
                  {' '}
                  · {new Date(e.created_at).toLocaleDateString('en-IN')}
                </span>
              </span>
              <b className={e.points < 0 ? 'text-amber-800' : 'text-green-700'}>
                {e.points > 0 ? '+' : ''}
                {e.points}
              </b>
            </li>
          ))}
        </ul>
      )}
      {canAdjust && (
        <div className="flex flex-wrap items-end gap-2">
          <Input
            className="w-24"
            inputMode="numeric"
            aria-label="Points to add or remove"
            placeholder="+50 or -20"
            value={points}
            onChange={(e) => setPoints(e.target.value)}
          />
          <Input
            className="w-56"
            aria-label="Reason for the adjustment"
            placeholder="Reason (required)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <Button
            size="sm"
            variant="outline"
            disabled={
              adjust.isPending || !Number.isInteger(n) || n === 0 || reason.trim().length < 3
            }
            onClick={() => adjust.mutate()}
          >
            Adjust points
          </Button>
          {adjust.isError && (
            <span className="text-destructive text-xs">{adjust.error.message}</span>
          )}
        </div>
      )}
    </div>
  )
}
