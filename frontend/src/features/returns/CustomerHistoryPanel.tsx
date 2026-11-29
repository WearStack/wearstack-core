import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { LoyaltyBox } from '@/features/customers/LoyaltyBox'
import { api } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import type { CustomerHistory } from '@/lib/types'
import { useAuthStore } from '@/stores/auth'

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString('en-IN') : '—')

/** What a customer has bought and returned, newest first. */
export function CustomerHistoryPanel({ customerId }: { customerId: string }) {
  const qc = useQueryClient()
  const canWrite = useAuthStore((s) => s.can('customer:write'))
  const optOut = useMutation({
    mutationFn: () =>
      api(`/customers/${customerId}/opt-out`, 'POST', { note: 'Recorded at the counter' }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['customer-history', customerId] })
      void qc.invalidateQueries({ queryKey: ['customers'] })
      void qc.invalidateQueries({ queryKey: ['segments'] })
    },
  })
  const q = useQuery({
    queryKey: ['customer-history', customerId],
    queryFn: () => api<CustomerHistory>(`/customers/${customerId}/history`),
  })
  if (q.isLoading) return <p className="p-3 text-sm text-ws-muted">Loading…</p>
  if (q.isError) return <p className="text-destructive p-3 text-sm">{q.error.message}</p>
  const h = q.data
  if (!h) return null
  const s = h.summary
  return (
    <div className="space-y-3 p-3" aria-label={`Purchase history of ${h.customer.name}`}>
      <div className="grid gap-2 text-sm sm:grid-cols-5">
        {[
          ['Orders', String(s.orders)],
          ['Spent (net)', formatMoney(s.net_spend)],
          ['Returned', formatMoney(s.returned_total)],
          ['Average order', formatMoney(s.average_order)],
          ['Last purchase', day(s.last_purchase)],
        ].map(([label, value]) => (
          <div key={label} className="rounded-lg bg-ws-bg p-2">
            <div className="text-xs text-ws-muted">{label}</div>
            <b className="text-ws-ink">{value}</b>
          </div>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-ws-muted">
          {h.customer.marketing_consent ? 'Agreed to receive offers' : 'Does not receive offers'}
        </span>
        {h.customer.marketing_consent && canWrite && (
          <button
            className="text-xs text-ws-blue underline"
            disabled={optOut.isPending}
            onClick={() => optOut.mutate()}
          >
            Record that they asked to stop
          </button>
        )}
      </div>
      <LoyaltyBox customerId={customerId} name={h.customer.name} />
      {h.purchases.length === 0 ? (
        <p className="text-sm text-ws-muted">No purchases yet.</p>
      ) : (
        <ul className="divide-y divide-ws-line text-sm">
          {h.purchases.map((p) => (
            <li key={p.sale_id} className="py-2">
              <div className="flex justify-between gap-2">
                <b className="text-ws-ink">
                  {p.invoice_number}{' '}
                  <span className="text-xs font-normal text-ws-muted">{day(p.sold_at)}</span>
                </b>
                <span>
                  {formatMoney(p.total)}
                  {Number(p.returned_total) > 0 && (
                    <span className="text-xs text-amber-800">
                      {' '}
                      · {formatMoney(p.returned_total)} returned
                    </span>
                  )}
                </span>
              </div>
              <div className="text-xs text-ws-muted">
                {p.lines
                  .map(
                    (l) =>
                      `${l.quantity} × ${l.product_name} (${l.variant_label})` +
                      (l.quantity_returned ? `, ${l.quantity_returned} returned` : ''),
                  )
                  .join(' · ')}
              </div>
            </li>
          ))}
        </ul>
      )}
      {h.returns.length > 0 && (
        <div>
          <h3 className="mb-1 text-xs font-semibold text-ws-muted uppercase">Credit notes</h3>
          <ul className="text-sm">
            {h.returns.map((r) => (
              <li key={r.return_id} className="flex justify-between gap-2">
                <span>
                  {r.credit_note_number}{' '}
                  <span className="text-xs text-ws-muted">
                    against {r.original_invoice_number} · {day(r.issued_at)}
                  </span>
                </span>
                <b>{formatMoney(r.total)}</b>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
