import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import { fromPaise, toPaise } from '@/lib/money'
import { useActiveStore } from '@/lib/useActiveStore'
import type { RegisterSession } from '@/lib/types'
import { fullDate } from '@/features/admin/format'

const field = (label: string, input: React.ReactNode) => (
  <label className="block space-y-1.5">
    <span className="text-sm leading-none font-medium">{label}</span>
    {input}
  </label>
)

function Figure({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className="rounded-lg border border-ws-line bg-white p-3">
      <div className="text-xs text-ws-muted">{label}</div>
      <div className={strong ? 'text-xl font-semibold text-ws-ink' : 'font-semibold text-ws-ink'}>
        {formatMoney(value)}
      </div>
    </div>
  )
}

const varianceText = (v: string) =>
  v.startsWith('-') ? `${formatMoney(v.slice(1))} short` : `${formatMoney(v)} over`

export function RegisterPage() {
  const qc = useQueryClient()
  const { storeId, store } = useActiveStore()
  const session = useQuery({
    queryKey: ['register', storeId],
    enabled: !!storeId,
    queryFn: () => api<RegisterSession | null>(`/register/current?store_id=${storeId}`),
  })
  const history = useQuery({
    queryKey: ['register-history', storeId],
    enabled: !!storeId,
    queryFn: () => api<RegisterSession[]>(`/register/sessions?store_id=${storeId}`),
  })
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['register', storeId] })
    void qc.invalidateQueries({ queryKey: ['register-history', storeId] })
  }

  const [float, setFloat] = useState('')
  const open = useMutation({
    mutationFn: () =>
      api<RegisterSession>('/register/open', 'POST', {
        store_id: storeId,
        opening_float: fromPaise(toPaise(float) ?? 0),
      }),
    onSuccess: () => {
      setFloat('')
      refresh()
    },
  })

  const [kind, setKind] = useState<'pay_in' | 'pay_out'>('pay_in')
  const [amount, setAmount] = useState('')
  const [reason, setReason] = useState('')
  const entry = useMutation({
    mutationFn: () =>
      api<RegisterSession>('/register/entries', 'POST', {
        store_id: storeId,
        kind,
        amount: fromPaise(toPaise(amount) ?? 0),
        reason,
      }),
    onSuccess: () => {
      setAmount('')
      setReason('')
      refresh()
    },
  })

  const [counted, setCounted] = useState('')
  const [note, setNote] = useState('')
  const close = useMutation({
    mutationFn: () =>
      api<RegisterSession>('/register/close', 'POST', {
        store_id: storeId,
        counted_cash: fromPaise(toPaise(counted) ?? 0),
        note: note.trim() || null,
      }),
    onSuccess: () => {
      setCounted('')
      setNote('')
      refresh()
    },
  })

  const s = session.data
  const countedPaise = toPaise(counted)
  const expectedPaise = s ? (toPaise(s.figures.expected_cash) ?? 0) : 0
  const diff = countedPaise === null ? null : countedPaise - expectedPaise
  const closed = history.data?.filter((x) => !x.is_open) ?? []

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-ws-ink">Cash register</h1>
        <p className="text-sm text-ws-muted">
          {store?.name ?? 'Store'}: open the drawer with a float, record cash in and out, and count
          it at closing. Expected cash is worked out from the sales and refunds.
        </p>
      </div>

      {session.isSuccess && !s && (
        <div className="max-w-md space-y-3 rounded-xl border border-ws-line bg-white p-4">
          <h2 className="font-semibold text-ws-ink">The register is closed</h2>
          {field(
            'Opening float (cash in the drawer)',
            <Input
              inputMode="decimal"
              placeholder="0.00"
              value={float}
              onChange={(e) => setFloat(e.target.value)}
            />,
          )}
          {open.isError && <p className="text-destructive text-sm">{open.error.message}</p>}
          <Button
            className="bg-ws-orange text-ws-ink hover:bg-ws-orange/90"
            disabled={open.isPending || toPaise(float) === null}
            onClick={() => open.mutate()}
          >
            Open register
          </Button>
        </div>
      )}

      {s && (
        <>
          <p className="text-sm text-ws-muted">
            Open since {fullDate(s.opened_at)} · opened by {s.opened_by_name ?? 'unknown'}
          </p>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Figure label="Opening float" value={s.figures.opening_float} />
            <Figure label="Cash sales" value={s.figures.cash_sales} />
            <Figure label="Paid in" value={s.figures.pay_ins} />
            <Figure label="Paid out" value={s.figures.pay_outs} />
            <Figure label="Cash refunds" value={s.figures.cash_refunds} />
            <Figure label="Expected in drawer" value={s.figures.expected_cash} strong />
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <div className="space-y-3 rounded-xl border border-ws-line bg-white p-4">
              <h2 className="font-semibold text-ws-ink">Cash in or out</h2>
              <div className="flex gap-2" role="radiogroup" aria-label="Direction">
                {(['pay_in', 'pay_out'] as const).map((k) => (
                  <Button
                    key={k}
                    size="sm"
                    variant={kind === k ? 'default' : 'outline'}
                    aria-pressed={kind === k}
                    onClick={() => setKind(k)}
                  >
                    {k === 'pay_in' ? 'Pay in' : 'Pay out'}
                  </Button>
                ))}
              </div>
              {field(
                'Amount',
                <Input
                  inputMode="decimal"
                  aria-label="Cash amount"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                />,
              )}
              {field(
                'Reason',
                <Input
                  aria-label="Cash reason"
                  placeholder="e.g. change float, paid the courier"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />,
              )}
              {entry.isError && <p className="text-destructive text-sm">{entry.error.message}</p>}
              <Button
                disabled={entry.isPending || !toPaise(amount) || reason.trim().length < 3}
                onClick={() => entry.mutate()}
              >
                Record {kind === 'pay_in' ? 'pay in' : 'pay out'}
              </Button>
              {s.entries.length > 0 && (
                <ul className="divide-y divide-ws-line text-sm">
                  {s.entries.map((e) => (
                    <li key={e.id} className="flex justify-between gap-2 py-1.5">
                      <span>
                        {e.kind === 'pay_in' ? 'In' : 'Out'}: {e.reason}
                        <span className="text-xs text-ws-muted"> · {e.user_name}</span>
                      </span>
                      <b>{formatMoney(e.amount)}</b>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="space-y-3 rounded-xl border border-ws-line bg-white p-4">
              <h2 className="font-semibold text-ws-ink">Close the register</h2>
              {field(
                'Cash counted in the drawer',
                <Input
                  inputMode="decimal"
                  aria-label="Cash counted"
                  value={counted}
                  onChange={(e) => setCounted(e.target.value)}
                />,
              )}
              {diff !== null && diff !== 0 && (
                <p role="status" className="text-sm text-amber-900">
                  {varianceText(fromPaise(diff))}. Write a note saying why.
                </p>
              )}
              {diff !== null &&
                diff !== 0 &&
                field(
                  'Note',
                  <Input
                    aria-label="Closing note"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />,
                )}
              {close.isError && <p className="text-destructive text-sm">{close.error.message}</p>}
              <Button
                disabled={
                  close.isPending || countedPaise === null || (diff !== 0 && note.trim() === '')
                }
                onClick={() => close.mutate()}
              >
                Close register
              </Button>
            </div>
          </div>
        </>
      )}

      {closed.length > 0 && (
        <div className="rounded-xl border border-ws-line bg-white p-4">
          <h2 className="mb-2 font-semibold text-ws-ink">Earlier shifts</h2>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-ws-muted">
                <th className="py-1">Opened</th>
                <th>Closed by</th>
                <th>Expected</th>
                <th>Counted</th>
                <th>Difference</th>
                <th>Note</th>
              </tr>
            </thead>
            <tbody>
              {closed.map((x) => (
                <tr key={x.id} className="border-t border-ws-line">
                  <td className="py-1.5">{fullDate(x.opened_at)}</td>
                  <td>{x.closed_by_name}</td>
                  <td>{formatMoney(x.figures.expected_cash)}</td>
                  <td>{x.counted_cash && formatMoney(x.counted_cash)}</td>
                  <td>
                    {x.variance === '0.00' || x.variance === null
                      ? 'Balanced'
                      : varianceText(x.variance)}
                  </td>
                  <td>{x.close_note ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
