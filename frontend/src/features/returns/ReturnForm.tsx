import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import { fromPaise, newId, toPaise } from '@/lib/money'
import type { ReturnPreview, ReturnReason, ReturnResult, ReturnableSale } from '@/lib/types'
import { useAuthStore } from '@/stores/auth'
import { Payments } from '@/features/pos/Payments'
import { paymentsReady, type PaymentRow } from '@/features/pos/paymentRules'
import { ExchangePicker, type ExchangeLine } from './ExchangePicker'
import {
  chosenQty,
  qtyIsValid,
  REASONS,
  returnLines,
  settlement,
  type LineChoice,
} from './returnRules'

const shortDate = (iso: string) => new Date(iso).toLocaleDateString('en-IN')

export function ReturnForm({
  sale,
  storeId,
  onDone,
}: {
  sale: ReturnableSale
  storeId: string
  onDone: (r: ReturnResult) => void
}) {
  const qc = useQueryClient()
  const can = useAuthStore((s) => s.can)
  const [choices, setChoices] = useState<Record<string, LineChoice>>({})
  const [reason, setReason] = useState<ReturnReason>('wrong_size')
  const [note, setNote] = useState('')
  const [exchange, setExchange] = useState(false)
  const [replacement, setReplacement] = useState<ExchangeLine[]>([])
  const [rows, setRows] = useState<PaymentRow[]>([])
  const [key, setKey] = useState(newId)

  const lines = returnLines(sale.lines, choices)
  const items = exchange
    ? replacement.map((l) => ({ variant_id: l.variant.variant_id, quantity: l.qty, discount: '0' }))
    : []
  const wantsExchange = exchange && items.length > 0
  const preview = useQuery({
    queryKey: ['return-preview', sale.sale_id, lines, items],
    enabled: lines.length > 0 && (!exchange || items.length > 0),
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: () =>
      api<ReturnPreview>('/returns/preview', 'POST', {
        sale_id: sale.sale_id,
        lines,
        exchange_items: items,
      }),
  })
  const p = lines.length > 0 ? preview.data : undefined
  const fresh = !!p && !preview.isPlaceholderData && !preview.isError
  const settle = settlement(p?.balance_due)
  const blocked = !!p?.needs_override && !can('return:override')

  const submit = useMutation({
    mutationFn: () => {
      const method = rows.map((r) => ({
        method: r.method,
        amount: fromPaise(toPaise(r.amount) ?? 0),
        reference: r.method === 'cash' ? null : r.reference.trim(),
      }))
      return api<ReturnResult>('/returns', 'POST', {
        idempotency_key: key,
        sale_id: sale.sale_id,
        reason_code: reason,
        note: note.trim() || null,
        lines,
        exchange_items: items,
        payments: settle.direction === 'collect' ? method : [],
        refunds: settle.direction === 'refund' ? method : [],
      })
    },
    onSuccess: (r) => {
      setKey(newId())
      void qc.invalidateQueries({ queryKey: ['lookup'] })
      void qc.invalidateQueries({ queryKey: ['stock'] })
      void qc.invalidateQueries({ queryKey: ['return-find'] })
      onDone(r)
    },
  })

  const settled =
    settle.direction === 'none' ||
    (paymentsReady(rows, settle.paise) && rows.length > 0 && settle.paise > 0)
  const ready = fresh && !blocked && settled && !submit.isPending && (!exchange || wantsExchange)
  const setChoice = (id: string, patch: Partial<LineChoice>) => {
    const current: LineChoice = choices[id] ?? { qty: '', restock: true }
    setChoices({ ...choices, [id]: { ...current, ...patch } })
  }

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-ws-line bg-white p-4">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="font-semibold text-ws-ink">
            Invoice {sale.invoice_number}{' '}
            <span className="text-sm font-normal text-ws-muted">
              · {shortDate(sale.sold_at)} · {sale.customer_name ?? 'Walk-in customer'} ·{' '}
              {formatMoney(sale.grand_total)}
            </span>
          </h2>
          {Number(sale.already_credited) > 0 && (
            <span className="text-xs text-ws-muted">
              Already credited: {formatMoney(sale.already_credited)}
            </span>
          )}
        </div>
        {sale.past_return_window && (
          <p role="alert" className="mb-3 rounded-md bg-amber-50 p-2 text-sm text-amber-900">
            This sale is more than {sale.return_window_days} days old.
            {can('return:override')
              ? ' You can accept it as a manager.'
              : ' A manager has to accept this return.'}
          </p>
        )}
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-ws-muted">
              <th className="py-1">Item</th>
              <th>Paid each</th>
              <th>Can return</th>
              <th>Return</th>
              <th>Back on shelf</th>
            </tr>
          </thead>
          <tbody>
            {sale.lines.map((l) => {
              const c = choices[l.sale_item_id]
              const qty = chosenQty(c, l)
              return (
                <tr key={l.sale_item_id} className="border-t border-ws-line">
                  <td className="py-2">
                    <b className="text-ws-ink">{l.product_name}</b>
                    <div className="text-xs text-ws-muted">
                      {l.variant_label} · {l.sku}
                    </div>
                  </td>
                  <td>{formatMoney(l.unit_paid)}</td>
                  <td>
                    {l.quantity_returnable} of {l.quantity_sold}
                  </td>
                  <td>
                    {l.quantity_returnable > 0 ? (
                      <Input
                        className="w-16"
                        inputMode="numeric"
                        aria-label={`Return quantity of ${l.product_name} ${l.variant_label}`}
                        aria-invalid={!qtyIsValid(c, l)}
                        value={c?.qty ?? ''}
                        onChange={(e) => setChoice(l.sale_item_id, { qty: e.target.value })}
                      />
                    ) : (
                      <span className="text-xs text-ws-muted">Returned</span>
                    )}
                  </td>
                  <td>
                    {qty > 0 && (
                      <label className="flex items-center gap-1.5 text-xs">
                        <input
                          type="checkbox"
                          checked={c?.restock ?? true}
                          onChange={(e) => setChoice(l.sale_item_id, { restock: e.target.checked })}
                        />
                        {c?.restock === false ? 'Damaged: not restocked' : 'Restock'}
                      </label>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-ws-muted">
          Customers are refunded the price they paid on this invoice, at the GST rate on it.
        </p>
      </div>

      {lines.length > 0 && (
        <>
          <div className="grid gap-4 rounded-xl border border-ws-line bg-white p-4 sm:grid-cols-2">
            <label className="block space-y-1.5">
              <span className="text-sm leading-none font-medium">Reason</span>
              <select
                className="border-input h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                value={reason}
                onChange={(e) => setReason(e.target.value as ReturnReason)}
              >
                {REASONS.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="block space-y-1.5">
              <span className="text-sm leading-none font-medium">Note (optional)</span>
              <Input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
            </label>
            <label className="flex items-center gap-2 text-sm sm:col-span-2">
              <input
                type="checkbox"
                checked={exchange}
                onChange={(e) => {
                  setExchange(e.target.checked)
                  setRows([])
                }}
              />
              This is an exchange: the customer takes other goods instead
            </label>
            {exchange && (
              <div className="sm:col-span-2">
                <ExchangePicker
                  storeId={storeId}
                  lines={replacement}
                  onChange={(l) => {
                    setReplacement(l)
                    setRows([])
                  }}
                />
              </div>
            )}
          </div>

          {preview.isError && (
            <p role="alert" className="text-destructive text-sm">
              {preview.error.message}
            </p>
          )}
          {p && (
            <div className="space-y-1 rounded-xl border border-ws-line bg-white p-4 text-sm">
              <div className="flex justify-between">
                <span>Credit note value</span>
                <b data-testid="credit-total">{formatMoney(p.credit_total)}</b>
              </div>
              {p.exchange_total && (
                <div className="flex justify-between">
                  <span>Replacement goods</span>
                  <b>{formatMoney(p.exchange_total)}</b>
                </div>
              )}
              <div className="flex justify-between border-t border-ws-line pt-1 text-base">
                <span>
                  {settle.direction === 'collect'
                    ? 'Customer pays'
                    : settle.direction === 'refund'
                      ? 'Refund the customer'
                      : 'Nothing to pay or refund'}
                </span>
                <b data-testid="balance">
                  {settle.direction === 'none' ? '—' : formatMoney(fromPaise(settle.paise))}
                </b>
              </div>
            </div>
          )}
          {fresh && settle.direction !== 'none' && (
            <Payments
              title={settle.direction === 'collect' ? 'Customer pays the difference' : 'Refund'}
              rows={rows}
              onChange={setRows}
              total={fromPaise(settle.paise)}
            />
          )}
          {blocked && (
            <p role="alert" className="text-sm text-amber-900">
              A manager has to accept this return because the sale is past the return window.
            </p>
          )}
          {submit.isError && <p className="text-destructive text-sm">{submit.error.message}</p>}
          <Button
            className="bg-ws-orange text-ws-ink hover:bg-ws-orange/90"
            disabled={!ready}
            onClick={() => submit.mutate()}
          >
            {submit.isPending
              ? 'Recording…'
              : wantsExchange
                ? 'Complete exchange'
                : 'Complete return'}
          </Button>
        </>
      )}
    </div>
  )
}
