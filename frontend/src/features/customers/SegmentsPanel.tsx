import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import type { Segment, SegmentMember } from '@/lib/types'

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString('en-IN') : '—')

/** Customers grouped by how they actually buy: who to thank, who to win back. */
export function SegmentsPanel() {
  const segments = useQuery({ queryKey: ['segments'], queryFn: () => api<Segment[]>('/segments') })
  const [open, setOpen] = useState<string | null>(null)
  const members = useQuery({
    queryKey: ['segment-members', open],
    enabled: !!open,
    queryFn: () => api<SegmentMember[]>(`/segments/${open}/members`),
  })
  if (segments.isError) return <p className="text-destructive text-sm">{segments.error.message}</p>
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {segments.data?.map((s) => (
          <button
            key={s.id}
            onClick={() => setOpen(open === s.id ? null : s.id)}
            aria-pressed={open === s.id}
            aria-label={`Segment ${s.label}`}
            className={`rounded-xl border bg-white p-3 text-left ${open === s.id ? 'border-ws-orange' : 'border-ws-line'}`}
          >
            <div className="text-xs text-ws-muted">{s.label}</div>
            <div className="text-2xl font-semibold text-ws-ink">{s.customers}</div>
            <div className="text-xs text-ws-muted">
              {s.with_consent} opted in · {formatMoney(s.net_spend)} spent
            </div>
          </button>
        ))}
      </div>
      {open && (
        <div className="rounded-xl border border-ws-line bg-white p-3">
          <p className="mb-2 text-sm text-ws-muted">
            {segments.data?.find((s) => s.id === open)?.description}
          </p>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-ws-muted">
                <th className="py-1">Customer</th>
                <th>Phone</th>
                <th>Orders</th>
                <th>Spent (net)</th>
                <th>Last purchase</th>
                <th>Offers</th>
              </tr>
            </thead>
            <tbody>
              {members.data?.map((m) => (
                <tr key={m.customer_id} className="border-t border-ws-line">
                  <td className="py-1.5 font-medium text-ws-ink">{m.name}</td>
                  <td>{m.phone ?? '—'}</td>
                  <td>{m.orders}</td>
                  <td>{formatMoney(m.net_spend)}</td>
                  <td>{day(m.last_purchase)}</td>
                  <td>{m.marketing_consent ? 'Opted in' : 'No'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {members.data?.length === 0 && (
            <p className="py-3 text-sm text-ws-muted">Nobody is in this segment right now.</p>
          )}
        </div>
      )}
    </div>
  )
}
