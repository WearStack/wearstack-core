import { useQuery } from '@tanstack/react-query'
import { useDeferredValue, useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, apiBlob } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import { useActiveStore } from '@/lib/useActiveStore'
import type { ReturnResult, ReturnableSale } from '@/lib/types'
import { useConnection } from '@/offline/connection'
import { ReturnForm } from './ReturnForm'

/** Find the sale a customer is bringing back, then return or exchange some or all of it. */
export function ReturnsPage() {
  const { storeId } = useActiveStore()
  const online = useConnection((s) => s.online)
  const [q, setQ] = useState('')
  const term = useDeferredValue(q.trim())
  const [picked, setPicked] = useState<ReturnableSale | null>(null)
  const [done, setDone] = useState<(ReturnResult & { pdfUrl: string | null }) | null>(null)

  useEffect(() => () => void (done?.pdfUrl && URL.revokeObjectURL(done.pdfUrl)), [done])

  const found = useQuery({
    queryKey: ['return-find', storeId, term],
    enabled: !!storeId && term.length >= 2 && online,
    queryFn: () =>
      api<ReturnableSale[]>(`/returns/find?store_id=${storeId}&q=${encodeURIComponent(term)}`),
  })

  const finish = async (r: ReturnResult) => {
    let pdfUrl: string | null = null
    try {
      pdfUrl = URL.createObjectURL(await apiBlob(`/returns/${r.id}/credit-note.pdf`))
    } catch {
      /* the return is recorded either way; the credit note can be reopened later */
    }
    setDone({ ...r, pdfUrl })
    setPicked(null)
    setQ('')
  }

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold text-ws-ink">Returns</h1>
        <p className="text-sm text-ws-muted">
          Take goods back against an invoice: refund, or exchange for something else.
        </p>
      </div>

      {!online && (
        <p role="alert" className="rounded-md bg-amber-50 p-3 text-sm text-amber-900">
          Returns need a connection, because they change stock and the invoice records. Please try
          again when you are back online.
        </p>
      )}

      {done && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-green-200 bg-green-50 p-4"
        >
          <div className="text-sm text-green-900">
            <b>
              {done.return_type === 'exchange' ? 'Exchange' : 'Return'} complete · credit note{' '}
              {done.credit_note_number}
            </b>
            <div>
              Credit {formatMoney(done.total)} against invoice {done.original_invoice_number}
              {done.exchange_invoice_number && ` · new invoice ${done.exchange_invoice_number}`}
              {done.replayed && ' · this return had already been recorded'}
            </div>
          </div>
          <div className="flex gap-2">
            {done.pdfUrl && (
              <a
                href={done.pdfUrl}
                target="_blank"
                rel="noreferrer"
                className="rounded-md bg-ws-blue px-3 py-2 text-sm font-medium text-white"
              >
                Open credit note (PDF)
              </a>
            )}
            <Button variant="outline" size="sm" onClick={() => setDone(null)}>
              Dismiss
            </Button>
          </div>
        </div>
      )}

      {picked ? (
        <>
          <Button variant="outline" size="sm" onClick={() => setPicked(null)}>
            ← Choose a different invoice
          </Button>
          <ReturnForm sale={picked} storeId={storeId} onDone={finish} />
        </>
      ) : (
        <div className="rounded-xl border border-ws-line bg-white p-4">
          <Input
            autoFocus
            className="max-w-md"
            placeholder="Invoice number, customer name or phone…"
            aria-label="Find a sale"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <ul className="mt-3 divide-y divide-ws-line">
            {found.data?.map((s) => {
              const left = s.lines.reduce((n, l) => n + l.quantity_returnable, 0)
              return (
                <li key={s.sale_id} className="flex flex-wrap items-center gap-3 py-3">
                  <div className="grow">
                    <b className="text-ws-ink">{s.invoice_number}</b>
                    <div className="text-xs text-ws-muted">
                      {new Date(s.sold_at).toLocaleDateString('en-IN')} ·{' '}
                      {s.customer_name ?? 'Walk-in customer'} · {formatMoney(s.grand_total)} ·{' '}
                      {left > 0
                        ? `${left} item${left === 1 ? '' : 's'} can be returned`
                        : 'fully returned'}
                    </div>
                  </div>
                  <Button
                    size="sm"
                    disabled={left === 0}
                    aria-label={`Return items from ${s.invoice_number}`}
                    onClick={() => setPicked(s)}
                  >
                    Return items
                  </Button>
                </li>
              )
            })}
          </ul>
          {term.length >= 2 && found.data?.length === 0 && (
            <p className="py-4 text-sm text-ws-muted">No invoice found for “{term}”.</p>
          )}
          {term.length < 2 && (
            <p className="pt-3 text-sm text-ws-muted">
              Type at least two characters of the invoice number (it is printed on the receipt), or
              the customer's name or phone.
            </p>
          )}
        </div>
      )}
    </div>
  )
}
